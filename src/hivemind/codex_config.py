"""Codex's MCP servers in ~/.codex/config.toml, for when `codex` is not installed.

With the `codex` command, `hm setup` lets `codex mcp add` write this file.
Without it, HiveMind writes its own `[mcp_servers.hivemind]` table here and
keeps every other line as it was: other tables, comments, blank lines and the
file's line endings. Only the `command` and `args` keys of that table are
replaced, so keys a user added to it (an env table, a timeout) stay. The new
text is checked to parse before the file is replaced, atomically, and the
previous copy is kept as `config.toml.hm-bak`.
"""
from __future__ import annotations

import json
import os
import re
import shutil
from pathlib import Path

_HEADER = re.compile(r"^\s*\[\[?\s*(?P<name>[^\]]*?)\s*\]\]?\s*(?:#.*)?$")
_KEY = re.compile(r"^\s*(?P<key>[A-Za-z0-9_-]+|\"[^\"]*\"|'[^']*')\s*=")


class CodexConfigError(Exception):
    pass


def config_path() -> Path:
    """$CODEX_HOME/config.toml, else ~/.codex/config.toml."""
    return Path(os.environ.get("CODEX_HOME") or (Path.home() / ".codex")) / "config.toml"


def _split_key(raw: str) -> tuple[str, ...]:
    """`mcp_servers."hivemind"` -> ("mcp_servers", "hivemind")."""
    parts, current, quote = [], "", None
    for char in raw:
        if quote:
            if char == quote:
                quote = None
            else:
                current += char
        elif char in "\"'":
            quote = char
        elif char == ".":
            parts.append(current.strip())
            current = ""
        else:
            current += char
    parts.append(current.strip())
    return tuple(parts)


def _read(path: Path) -> tuple[str, str]:
    """(text with \\n line ends, the file's own line end).

    CodexConfigError when the file is there but cannot be read as text.
    """
    if not path.exists():
        return "", "\n"
    try:
        raw = path.read_bytes().decode("utf-8-sig")
    except (OSError, UnicodeDecodeError) as error:
        raise CodexConfigError(f"{path} could not be read ({error}); left it untouched") from error
    newline = "\r\n" if "\r\n" in raw else "\n"
    return raw.replace("\r\n", "\n"), newline


def _parse(text: str, path: Path) -> dict:
    """The `mcp_servers` tables of `text`; CodexConfigError when it does not parse."""
    if not text.strip():
        return {}
    try:
        import tomllib
    except ModuleNotFoundError:  # Python 3.10 has no TOML reader
        return _light_servers(text)
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as error:
        raise CodexConfigError(f"{path} is not valid TOML ({error}); left it untouched") from error
    found = data.get("mcp_servers")
    if not isinstance(found, dict):
        return {}
    return {str(name): value for name, value in found.items() if isinstance(value, dict)}


def servers(path: Path | None = None) -> dict:
    """Every `[mcp_servers.<name>]` table, as {name: {key: value}}."""
    path = path or config_path()
    return _parse(_read(path)[0], path)


def _light_servers(text: str) -> dict:
    """A small reader for Python 3.10: one-line keys of mcp_servers tables."""
    found: dict = {}
    current = None
    for line in text.split("\n"):
        header = _HEADER.match(line)
        if header:
            name = _split_key(header.group("name"))
            current = found.setdefault(name[1], {}) if len(name) == 2 and name[0] == "mcp_servers" else None
            continue
        if current is None or "=" not in line:
            continue
        key, value = line.split("=", 1)
        try:
            current[key.strip().strip("\"'")] = json.loads(value.split(" #")[0].strip())
        except ValueError:
            current[key.strip().strip("\"'")] = value.strip()
    return found


def _span(lines: list[str], name: str) -> tuple[int, int] | None:
    """(header line, end) of `[mcp_servers.<name>]`; end is the next header."""
    start = None
    for index, line in enumerate(lines):
        header = _HEADER.match(line)
        if not header:
            continue
        if start is not None:
            return start, index
        if _split_key(header.group("name")) == ("mcp_servers", name):
            start = index
    return (start, len(lines)) if start is not None else None


def _value_end(lines: list[str], index: int) -> int:
    """The line after the value starting on `lines[index]`; arrays may span lines."""
    depth, quote = 0, None
    for position in range(index, len(lines)):
        text = lines[position] if position > index else lines[position].split("=", 1)[1]
        escaped = False
        for char in text:
            if quote:
                if escaped:
                    escaped = False
                elif char == "\\" and quote == '"':
                    escaped = True
                elif char == quote:
                    quote = None
            elif char in "\"'":
                quote = char
            elif char == "#":
                break
            elif char == "[":
                depth += 1
            elif char == "]":
                depth -= 1
        if depth <= 0:
            return position + 1
    return len(lines)


def _entry_lines(entry: dict) -> dict[str, str]:
    # JSON string escapes are valid TOML basic strings, Windows paths included.
    args = ", ".join(json.dumps(arg) for arg in entry["args"])
    return {"command": f"command = {json.dumps(entry['command'])}", "args": f"args = [{args}]"}


def _write(path: Path, text: str, newline: str) -> None:
    _parse(text, path)  # never write a file Codex could not read
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + ".hm-tmp")
    temp.write_bytes(text.replace("\n", newline).encode("utf-8"))
    if path.exists():
        shutil.copy2(path, path.with_name(path.name + ".hm-bak"))
    os.replace(temp, path)


def upsert(name: str, entry: dict, path: Path | None = None) -> str:
    """Add or update `[mcp_servers.<name>]`: 'added', 'updated' or 'unchanged'.

    Raises CodexConfigError, writing nothing, when the file does not parse.
    """
    path = path or config_path()
    text, newline = _read(path)
    _parse(text, path)
    lines = text.split("\n") if text else []
    wanted = _entry_lines(entry)
    span = _span(lines, name)
    if span is None:
        while lines and not lines[-1].strip():
            lines.pop()
        body = [f"[mcp_servers.{name}]", wanted["command"], wanted["args"]]
        new_lines = lines + ([""] if lines else []) + body + [""]
        state = "added"
    else:
        start, end = span
        kept: list[str] = []
        seen: set[str] = set()
        index = start + 1
        while index < end:
            key = _KEY.match(lines[index])
            key_name = key.group("key").strip("\"'") if key else None
            if key_name in wanted:
                if key_name not in seen:
                    kept.append(wanted[key_name])
                    seen.add(key_name)
                index = min(_value_end(lines, index), end)
                continue
            kept.append(lines[index])
            index += 1
        missing = [wanted[key] for key in ("command", "args") if key not in seen]
        new_lines = lines[: start + 1] + missing + kept + lines[end:]
        state = "updated"
    new_text = "\n".join(new_lines)
    if new_text == text:
        return "unchanged"
    _write(path, new_text, newline)
    return state


def remove(name: str, path: Path | None = None) -> bool:
    """Drop `[mcp_servers.<name>]` and its sub-tables; True when one was there."""
    path = path or config_path()
    text, newline = _read(path)
    kept: list[str] = []
    dropping = changed = False
    for line in text.split("\n") if text else []:
        header = _HEADER.match(line)
        if header:
            dropping = _split_key(header.group("name"))[:2] == ("mcp_servers", name)
            changed = changed or dropping
        if not dropping:
            kept.append(line)
    if not changed:
        return False
    _write(path, "\n".join(kept), newline)
    return True
