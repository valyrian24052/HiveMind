"""`hm export --format md|json`: one project's whole memory in one file.

It reads this project's `.hivemind/` and nothing else: the event log,
purpose.md and plan.md. Nothing comes from the project list, the session
files or any other project, and the folder's path is left out as well, so
the file can be handed on without saying where the project lives.

The JSON form keeps every record as stored (with its id); the Markdown form
is for reading, with each record once, under its issue or its kind.
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import typer

from hivemind import memory_control
from hivemind.models import Event, superseded_ids, utc_now_iso
from hivemind.storage import (
    PLAN_FILE,
    PURPOSE_FILE,
    HiveMindError,
    require_mem_dir,
)

FORMATS = ("md", "json")
EXPORT_VERSION = 1
_FENCE = re.compile(r"^\s*(```|~~~)")
_HEADING = re.compile(r"^(#{1,6})(\s)")


def project_name(root: Path) -> str:
    """The name the project is registered under, else its folder's name."""
    try:
        from hivemind.project_registry import load_registry

        record = load_registry().find(str(root))
        if record is not None:
            return record.name
    except Exception:  # noqa: BLE001 - the folder name will do
        pass
    return root.name


def _read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except OSError:
        return ""


def build_json(root: Path) -> str:
    lines = memory_control.load_log(root)
    memory = require_mem_dir(root)
    from hivemind import __version__

    payload = {
        "hivemind_export": EXPORT_VERSION,
        "hivemind_version": __version__,
        "project": project_name(root),
        "exported_at": utc_now_iso(),
        "events": [{**line.data, "id": line.event.id} for line in lines],
        "purpose": _read(memory / PURPOSE_FILE),
        "plan": _read(memory / PLAN_FILE),
    }
    return json.dumps(payload, indent=2, ensure_ascii=False) + "\n"


def _flat(text: str | None) -> str:
    return " ".join((text or "").split())


def _line(event: Event, retired: set[str]) -> list[str]:
    outcome = f" ({event.outcome})" if event.outcome else ""
    where = f" [{_flat(event.location)}]" if event.location else ""
    note = " (replaced by a later decision)" if event.id in retired else ""
    edited = f", edited {event.edited_at[:10]}" if event.edited_at else ""
    lines = [
        f"- {event.timestamp[:10]} {event.type}{outcome}: {_flat(event.summary)}{where}{note} "
        f"`{event.id}`{edited}"
    ]
    if event.notes:
        lines.append(f"  - notes: {_flat(event.notes)}")
    return lines


def _demoted(markdown: str) -> list[str]:
    """`markdown` with each heading two levels down, code blocks untouched."""
    out: list[str] = []
    fenced = False
    for line in markdown.splitlines():
        if _FENCE.match(line):
            fenced = not fenced
        elif not fenced:
            match = _HEADING.match(line)
            if match:
                level = min(len(match.group(1)) + 2, 6)
                line = "#" * level + line[len(match.group(1)):]
        out.append(line)
    return out


def build_markdown(root: Path) -> str:
    events = memory_control.unique_events(memory_control.load_log(root))
    retired = superseded_ids(events)
    memory = require_mem_dir(root)
    name = project_name(root)
    out = [
        f"# HiveMind memory: {name}",
        "",
        f"_Exported {utc_now_iso()[:10]} with `hm export --format md`. This file holds "
        "this one project's memory and nothing from any other project._",
        "",
    ]

    issues: dict[str, list[Event]] = {}
    for event in events:
        if event.issue_id:
            issues.setdefault(event.issue_id, []).append(event)
    titled = {
        issue_id: next(e for e in group if e.type == "issue")
        for issue_id, group in issues.items()
        if any(e.type == "issue" for e in group)
    }
    placed: set[str] = set()

    out.append("## Issues")
    if not titled:
        out += ["", "None logged."]
    for issue_id in sorted(titled, key=lambda i: (not i.isdecimal(), int(i) if i.isdecimal() else 0, i)):
        group = issues[issue_id]
        state = "fixed" if any(e.type == "fix" for e in group) else "open"
        out += ["", f"### #{issue_id} {_flat(titled[issue_id].summary)} ({state})"]
        for event in group:
            out += _line(event, retired)
            placed.add(event.id)

    for title, kind in (("Decisions", "decision"), ("Notes", "note")):
        rows = [e for e in events if e.type == kind and e.id not in placed]
        out += ["", f"## {title}", ""]
        if not rows:
            out.append("None logged.")
        for event in rows:
            out += _line(event, retired)
            placed.add(event.id)

    others = [e for e in events if e.id not in placed]
    if others:
        out += ["", "## Other records", ""]
        for event in others:
            out += _line(event, retired)

    for title, file_name in (("Purpose", PURPOSE_FILE), ("Plan", PLAN_FILE)):
        text = _read(memory / file_name).strip()
        out += ["", f"## {title}", ""]
        out += _demoted(text) if text else ["Empty."]
    return "\n".join(out) + "\n"


def _print_exact(text: str) -> None:
    """Print `text`; into a pipe or file, as UTF-8 bytes, unchanged.

    The console stream may fold characters it cannot show (an em dash becomes
    "--", see glyphs.py). That is fine on screen, but an export redirected to
    a file must keep the text as stored.
    """
    stream = sys.stdout
    buffer = getattr(stream, "buffer", None)
    try:
        to_screen = stream.isatty()
    except (AttributeError, ValueError):
        to_screen = False
    if buffer is None or to_screen:
        typer.echo(text, nl=False)
        return
    stream.flush()
    buffer.write(text.encode("utf-8"))
    buffer.flush()


def run(fmt: str, output: Path | None = None, root: Path | None = None) -> None:
    fmt = (fmt or "").strip().lower()
    if fmt not in FORMATS:
        typer.echo(f"Error: unknown format '{fmt}'. Use md or json.", err=True)
        raise typer.Exit(1)
    try:
        root_path = require_mem_dir(root).parent
        text = build_json(root_path) if fmt == "json" else build_markdown(root_path)
    except HiveMindError as error:
        typer.echo(f"Error: {error}", err=True)
        raise typer.Exit(1) from error
    if output is None:
        _print_exact(text)
        return
    target = output.expanduser()
    try:
        target.write_bytes(text.encode("utf-8"))
    except OSError as error:
        typer.echo(f"Error: could not write {target}: {error}", err=True)
        raise typer.Exit(1) from error
    typer.echo(f"Exported the memory of '{project_name(root_path)}' to {target}.")
