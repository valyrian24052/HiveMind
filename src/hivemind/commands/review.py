"""`hm review`: list what makes this project's memory noisy, and how to tidy it.

The same list the `review_memory` MCP tool gives an assistant, with `hm`
commands in place of tool calls. It only reads; see hivemind/review.py.
"""
from __future__ import annotations

from pathlib import Path

import typer

from hivemind.review import review_text


def run(root: Path | None = None) -> None:
    typer.echo(review_text(root, audience="person"))
