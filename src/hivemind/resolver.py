"""One answer to "which project is this call for?".

HiveMind binds each agent session to one project. Claude Code starts one MCP
server process per session, so the binding lives in that process (see
mcp_server._target). This module only decides; it is side-effect free: it
never chdir()s, never initialises a project, never writes to the registry.

Precedence, highest first:

  1. The project this session is bound to. A server started inside a project
     folder, or with ``--root`` / ``$HIVEMIND_ROOT``, is bound from the
     start; an unbound one is bound by its first resolved call. A call naming
     a different project is an error, never a redirect: one session holds one
     project's memory.
  2. An explicit project argument on the call (id, alias, or path).
  3. Walking up from the working directory, like git: the session was started
     inside a project folder.
  4. Nothing: NoProjectError. A session with no project gets no project's
     memory; mcp_server may send its writes to the session's own scratch
     memory (scratch.py) instead.

A folder whose memory an older version wrote is not a project yet: every
path that lands on one says so and asks for `hm init`, which upgrades it.

Upstream also fell back to client roots, a machine-wide "active project" set
by ``hm project use``, and "the only registered project". HiveMind drops all
three: the active project is shared by every window on the machine, and the
other two choose a project the user never named.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from hivemind import legacy
from hivemind.project_registry import ProjectRecord, load_registry
from hivemind.storage import MEM_DIR, discover_mem_dir


class ResolutionError(RuntimeError):
    """No project could be chosen. The message tells the caller how to fix it."""


class NoProjectError(ResolutionError):
    """Nothing named a project and the folder is none: the session has no
    project. A write may go to the session's scratch memory instead
    (mcp_server); a wrong name or a folder that needs `hm init` is never this."""


@dataclass(frozen=True)
class Resolution:
    root: Path
    source: str  # bound | explicit | cwd | scratch (mcp_server)
    name: str
    # Items this call moved from the conversation's scratch memory into the
    # project, when it is the call that bound the conversation (mcp_server).
    merged: int = 0

    def describe(self) -> str:
        return f"{self.name} ({self.source})"


def _initialised(path: Path) -> bool:
    # The home folder's `.hivemind/` is HiveMind's own folder, not memory:
    # project="<home path>" must not open it as a project.
    from hivemind.session_marker import is_machine_folder

    return (path / MEM_DIR).is_dir() and not is_machine_folder(path / MEM_DIR)


def _known() -> str:
    names = [r.name for r in load_registry().projects]
    return ", ".join(names) if names else "none registered"


def _require_initialised(path: Path, message: str) -> None:
    """Raise `message`, or the upgrade message, unless `path` has memory."""
    if _initialised(path):
        return
    if legacy.has_legacy_memory(path):
        raise ResolutionError(legacy.upgrade_message(path))
    raise ResolutionError(message)


def _from_record(record: ProjectRecord, source: str) -> Resolution:
    _require_initialised(
        record.path,
        f"'{record.name}' is registered at {record.path}, but that folder has "
        f"no {MEM_DIR}/ any more. Run `hm init` there, or "
        f"`hm project remove {record.name}`.",
    )
    return Resolution(root=record.path, source=source, name=record.name)


def resolve(
    explicit: str | None = None,
    bound: Path | None = None,
    switch: str = "Start a new session",
) -> Resolution:
    """Return the project this call belongs to, or raise with what to do.

    `switch` tells the user how to move to another project: the server says
    "Run /clear or start a new session" once it has seen the session hook.
    """
    registry = load_registry()

    # 1. A bound session is a boundary, not a default. It outranks even an
    #    explicit argument, and a mismatched argument is an error, never
    #    silently ignored: an agent told "beta" must not believe its write
    #    went to beta, and must not read beta's memory into alpha's session.
    if bound is not None:
        _require_initialised(
            bound,
            f"This session is bound to {bound}, which has no {MEM_DIR}/ — "
            f"run `hm init` there first.",
        )
        record = registry.find(str(bound))
        name = record.name if record else bound.name
        if explicit:
            wanted = registry.find(explicit)
            same = (wanted is not None and wanted.path == bound) or (
                explicit in (name, str(bound))
            )
            if not same:
                raise ResolutionError(
                    f"This session is bound to '{name}' and cannot open "
                    f"'{explicit}'. One session holds one project's memory. "
                    f"{switch} to work on '{explicit}'. If the user asked only "
                    f"to read its memory here, read_across(source=\"{explicit}\") "
                    "asks them first."
                )
        return Resolution(root=bound, source="bound", name=name)

    # 2. explicit — authoritative, and a hard error when wrong
    if explicit:
        record = registry.find(explicit)
        if record is not None:
            return _from_record(record, "explicit")
        candidate = Path(explicit).expanduser()
        if candidate.is_dir():
            _require_initialised(
                candidate, f"{candidate} has no {MEM_DIR}/ — run `hm init` there first."
            )
            return Resolution(
                root=candidate.resolve(), source="explicit", name=candidate.name
            )
        older = legacy.nearest_legacy_project()
        if older is not None:
            # Most likely the name the older version gave this folder.
            raise ResolutionError(
                f"No project '{explicit}' is registered. {legacy.upgrade_message(older)}"
            )
        raise ResolutionError(
            f"No project '{explicit}' — not a registered id, alias, or path. "
            f"Registered: {_known()}"
        )

    # 3. working directory, like git
    found = discover_mem_dir()
    if found is not None:
        root = found.parent
        record = registry.find(str(root))
        return Resolution(
            root=root, source="cwd", name=record.name if record else root.name
        )

    # 4. no project, no memory
    older = legacy.nearest_legacy_project()
    if older is not None:
        raise ResolutionError(legacy.upgrade_message(older))
    raise NoProjectError(
        "No project is loaded in this session. Ask the user which project to "
        "use, then pass project=\"<name>\": that binds this session to it. "
        f"Registered: {_known()}"
    )
