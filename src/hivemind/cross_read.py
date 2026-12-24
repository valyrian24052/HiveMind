"""Reading memory across the line, with the user's yes every time.

HiveMind has two kinds of memory: each project's, and scratch memory, which
sessions outside any project share. A conversation reads its own kind only:
its project's memory, or scratch memory when it has no project. Reading across
the line (a project's conversation reading scratch memory or another project,
or a conversation outside any project reading a project) goes through one
MCP tool, `read_across`, and the user approves each call.

The approval is Claude Code's own permission prompt, which Claude cannot
answer or skip: `hm setup` adds an ask rule for the tool to Claude Code's user
settings (`permissions.ask`, `mcp__hivemind__read_across`). An ask rule makes
Claude Code ask in every permission mode, auto and bypassPermissions included,
and it outranks every allow rule, so no "always allow" or allow-all setting
lifts it (decided 2026-12-20: no standing yes for now). The prompt shows the
source and the query.

The server cannot see that prompt, so it refuses the tool unless both hold
(`refusal`): the client is Claude Code (its session marker, or the session id
Claude Code gives its servers), and the ask rule is in place. Another client,
such as Codex, has no such prompt and is always refused.

The tool never binds the conversation, moves nothing and writes no memory.
"""
from __future__ import annotations

import re

from hivemind import claude_permissions
from hivemind.claude_redirect import CHANGED, FAILED, OK, Outcome

TOOL = "read_across"
SERVER = "hivemind"
LABEL = "Reads across projects"
SCRATCH_NAMES = frozenset({"scratch", "scratch memory"})
# What HiveMind recognises as its ask rule, under any server name the user
# registered it as.
OURS = re.compile(r"^mcp__.+__" + TOOL + r"$")


def ask_rule(server: str | None = None) -> str:
    return f"mcp__{server or server_name()}__{TOOL}"


def server_name() -> str:
    """The name Claude Code knows HiveMind's server by: `hivemind`, unless
    the user registered it under another name."""
    try:
        from hivemind.commands.setup import CLAUDE, registration

        state, name = registration(CLAUDE)
    except Exception:  # noqa: BLE001 - the usual name
        return SERVER
    return name if state in ("unchanged", "pinned", "other") and name else SERVER


def _ours(rule: object) -> bool:
    return isinstance(rule, str) and bool(OURS.match(rule))


def read_state() -> tuple[list[str], str]:
    """(HiveMind's ask rules in Claude Code's user settings, problem)."""
    return claude_permissions.present("ask", _ours)


def asked() -> bool:
    """True when Claude Code asks the user before every read_across call."""
    present, problem = read_state()
    return bool(present) and not problem


def ensure() -> Outcome:
    """Make Claude Code ask before every read across the line."""
    status, problem = claude_permissions.sync("ask", _ours, [ask_rule()])
    if status == FAILED:
        return Outcome(FAILED, f"{problem}; until then HiveMind refuses reads across projects")
    return Outcome(status, f"Claude Code asks you before each one (an ask rule in {claude_permissions.USER_SHOWN})")


def remove() -> Outcome:
    present, problem = read_state()
    if problem or not present:
        return Outcome(OK, "nothing to remove")
    status, problem = claude_permissions.sync("ask", _ours, [])
    if status == FAILED:
        return Outcome(FAILED, problem)
    return Outcome(CHANGED, f"removed HiveMind's ask rule from {claude_permissions.USER_SHOWN}")


def refusal(claude_code: bool) -> str:
    """Why read_across may not run now, or "" when Claude Code asked the user."""
    if not claude_code:
        return (
            "read_across works only in Claude Code, which asks the user to approve each "
            "call. This client cannot ask, so memory outside this conversation stays closed."
        )
    if not asked():
        return (
            "Claude Code is not set to ask the user before reads across projects, so HiveMind "
            "refuses them. Tell the user to run `hm setup` in a terminal, then try again."
        )
    return ""


def is_scratch(source: str) -> bool:
    return source.strip().lower() in SCRATCH_NAMES


def header(name: str) -> str:
    """The first line of every reply: whose memory this is, and what not to do."""
    return (
        f"From {name} (read across, approved by the user). It is not this conversation's "
        "memory: record nothing from it here unless the user asks."
    )
