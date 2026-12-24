"""HiveMind's own rules in Claude Code's user settings (`permissions`).

Two features keep rules there: the lock's deny rules (memory_lock) and the
ask rule that makes Claude Code ask the user before each read across the line
(cross_read). The same rules hold for both:

- Only the rules HiveMind wrote are its own; every other rule and key stays.
- A settings file that is not valid JSON, or whose `permissions` has another
  shape, is left alone, and the caller says so.
- A list emptied of HiveMind's rules is dropped, and so is a `permissions`
  table left empty.
"""
from __future__ import annotations

from typing import Callable

from hivemind import claude_redirect
from hivemind.claude_redirect import CHANGED, FAILED, OK

USER_SHOWN = claude_redirect.USER_SHOWN
UNRECOGNISED = "has a permissions entry HiveMind does not recognise"


def problem_text(detail: str) -> str:
    """`detail` after the file's name: "is not valid JSON (...)", "has ..."."""
    return detail if detail.startswith("has ") else f"is {detail}"


def _rules(data: dict, kind: str) -> list | None:
    """The settings' permissions.<kind> list, or None when it has another shape."""
    permissions = data.get("permissions", {})
    if not isinstance(permissions, dict):
        return None
    rules = permissions.get(kind, [])
    return rules if isinstance(rules, list) else None


def present(kind: str, ours: Callable[[object], bool]) -> tuple[list[str], str]:
    """(HiveMind's rules in permissions.<kind>, why the file could not be read)."""
    data, _, problem = claude_redirect._load(claude_redirect.user_settings_path())
    if problem:
        return [], problem
    rules = _rules(data or {}, kind)
    if rules is None:
        return [], UNRECOGNISED
    return [rule for rule in rules if ours(rule)], ""


def sync(kind: str, ours: Callable[[object], bool], wanted: list[str]) -> tuple[str, str]:
    """Make HiveMind's rules in permissions.<kind> exactly `wanted`, keeping
    every other rule where it is. Returns (OK | CHANGED | FAILED, problem)."""
    path = claude_redirect.user_settings_path()
    data, raw, problem = claude_redirect._load(path)
    if problem:
        return FAILED, f"{USER_SHOWN} {problem_text(problem)}, so HiveMind left it alone. Fix it, then run hm setup."
    data = {} if data is None else data
    rules = _rules(data, kind)
    if rules is None:
        return FAILED, f"{USER_SHOWN} {UNRECOGNISED}, so it left it alone"
    kept = [rule for rule in rules if not ours(rule) or rule in wanted]
    new = kept + [rule for rule in wanted if rule not in kept]
    if new == rules:
        return OK, ""
    permissions = data.get("permissions")
    if not isinstance(permissions, dict):
        permissions = data["permissions"] = {}
    if new:
        permissions[kind] = new
    else:
        permissions.pop(kind, None)
        if not permissions:
            data.pop("permissions", None)
    try:
        claude_redirect._save(path, data, raw)
    except OSError as error:
        return FAILED, f"could not write {USER_SHOWN} ({error})"
    return CHANGED, ""
