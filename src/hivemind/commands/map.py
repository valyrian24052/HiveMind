"""`hm map`: ask the code map (code_map.py) from the command line, as the
MCP tools get_project_map, find_symbol and who_uses do."""
from __future__ import annotations

from pathlib import Path

import typer

from hivemind.storage import require_mem_dir


def run(
    path: str | None = None,
    find: str | None = None,
    uses: str | None = None,
    depth: int = 1,
    build: bool = False,
    root: Path | None = None,
) -> None:
    from hivemind import code_map

    project = require_mem_dir(root).parent
    if build:
        out, data = code_map.write(project)
        s = data["stats"]
        typer.echo(
            f"Built {out}\n"
            f"  {s['files']} files, {s['symbols']} definitions, "
            f"{s['imports']} import links, {s['references']} references"
        )
        return
    if find:
        typer.echo(code_map.symbol_report(code_map.current(project), find))
    elif uses:
        typer.echo(code_map.users_report(code_map.current(project), uses, depth))
    else:
        typer.echo(code_map.answer(project, path))
