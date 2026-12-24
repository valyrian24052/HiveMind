"""What we actually tell the model.

Two reports against 0.3.2 that were not code bugs but gaps in guidance:

  #14 — Antigravity called tools without a project name, got refused, read the
        error, and retried correctly. A wasted round trip every session,
        because nothing ever told it the name.

  #17 — summary.md accumulated contradicting decisions. `supersedes` has
        existed since 0.1.4 and the summary renderer honours it, but
        AI_INSTRUCTIONS.md mentioned it zero times in 12,503 characters, so
        models never called it. The reporter's own model said as much.

HiveMind then found the opposite problem: the same rules were written on every
surface, about 3,000 tokens loaded in every session. Now the rules live in one
place, AI_INSTRUCTIONS.md, which start_session returns. The MCP server's
instructions and the CLAUDE.md/AGENTS.md bridge only send the agent there.

These assert the guidance exists where a client reads it, and stays small. They
are deliberately about content, not formatting.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from hivemind.commands.init import _claude_md_bridge
from hivemind.storage import RECORD_CHARS, TITLE_CHARS, ai_instructions


def _mcp_instructions() -> str:
    from hivemind import mcp_server

    return mcp_server.mcp.instructions or ""


def _tokens(text: str) -> int:
    """The usual estimate: about four characters per token."""
    return len(text) // 4


# ── #14: the agent should not have to learn its project name from an error ──

def test_the_bridge_names_the_project():
    bridge = _claude_md_bridge("checkout-api")
    assert "checkout-api" in bridge
    assert 'project="checkout-api"' in bridge


def test_the_bridge_is_still_valid_without_a_name():
    """Registration is best-effort; a missing name must not break the block."""
    bridge = _claude_md_bridge(None)
    assert "## HiveMind" in bridge
    assert "start_session()" in bridge
    assert "registered with HiveMind as" not in bridge


def test_init_writes_the_registered_name_into_claude_md(tmp_path, monkeypatch):
    from conftest import set_fake_home
    from hivemind.commands.init import run as init_run

    set_fake_home(monkeypatch, tmp_path / "home")
    monkeypatch.setenv("HIVEMIND_HOME", str(tmp_path / "pm"))
    project = tmp_path / "checkout-api"
    project.mkdir()
    monkeypatch.chdir(project)
    init_run(root=project, bridge=True)  # the block is opt-in in HiveMind

    text = (project / "CLAUDE.md").read_text(encoding="utf-8")
    assert "checkout-api" in text, "an agent reading CLAUDE.md cannot learn the name"


# ── #17: retiring a decision has to be discoverable ─────────────────────────

def _schema(tool_name: str) -> dict:
    import asyncio

    from hivemind import mcp_server

    for tool in asyncio.run(mcp_server.mcp.list_tools()):
        if tool.name == tool_name:
            return getattr(tool, "inputSchema", None) or tool.input_schema
    raise AssertionError(f"no tool {tool_name}")


@pytest.mark.parametrize("surface,getter", [
    ("AI_INSTRUCTIONS.md (start_session, get_instructions)", ai_instructions),
    ("add_decision's supersedes argument",
     lambda: _schema("add_decision")["properties"]["supersedes"]["description"]),
])
def test_supersedes_is_documented_where_agents_learn_it(surface, getter):
    """A mechanism a model cannot discover is a mechanism that does not exist."""
    text = getter().lower()
    assert "supersede" in text, f"{surface} never mentions supersedes"


# ── #18: every call shape we show must use the tool's real arguments ────────
#
# 0.3.2 told agents to call precheck_file(path); the parameter is file_path, so
# every call failed validation — the guidance was fixed by hand (#22) and the
# README still said get_issue(id) where the parameter is issue_id. Agents copy
# the call shape they are shown, so a wrong name is a failed call every time.
# Rather than pin one tool at a time, read every tool's real signature off the
# server and check every call written on every surface that teaches one.

_REPO = Path(__file__).resolve().parents[1]


def _tool_params() -> dict[str, list[str]]:
    """{tool name: its real parameter names}, from what the server registers."""
    import asyncio
    import inspect

    from hivemind import mcp_server

    params = {}
    for tool in asyncio.run(mcp_server.mcp.list_tools()):
        fn = getattr(mcp_server, tool.name)
        fn = getattr(fn, "fn", fn)  # some SDK versions wrap the callable
        params[tool.name] = list(inspect.signature(fn).parameters)
    return params


def _split_args(arglist: str) -> list[str]:
    """Split a call's argument text on top-level commas, ignoring quoted ones."""
    args, depth, quote, cur = [], 0, None, []
    for ch in arglist:
        if quote:
            quote = None if ch == quote else quote
        elif ch in "\"'":
            quote = ch
        elif ch in "([{":
            depth += 1
        elif ch in ")]}":
            depth -= 1
        elif ch == "," and depth == 0:
            args.append("".join(cur))
            cur = []
            continue
        cur.append(ch)
    args.append("".join(cur))
    return [a.strip() for a in args if a.strip()]


def _argument_names_shown(text: str, tool: str) -> list[str]:
    """Every argument *name* written in a `tool(...)` call in `text`.

    Quoted values and literals are not names: `outcome="failed"` names
    `outcome`, and `precheck_file('index.html')` names nothing. A bare
    identifier (`precheck_file(file_path)`) is a placeholder for an argument,
    so it has to be one.
    """
    import re

    names = []
    for call in re.finditer(rf"(?<![\w.]){tool}\(([^()]*)\)", text):
        for arg in _split_args(call.group(1)):
            keyword = re.match(r"(\w+)\s*=(?!=)", arg)
            if keyword:
                names.append(keyword.group(1))
            elif re.fullmatch(r"[A-Za-z_]\w*", arg) and arg not in {"None", "True", "False"}:
                names.append(arg)
    return names


def _doc_files() -> list[Path]:
    found = [_REPO / "README.md", _REPO / "TUTORIAL.md", _REPO / "llms.txt"]
    found += sorted((_REPO / "docs").glob("**/*.md"))
    return [f for f in found if f.exists()]


_SURFACES = [
    ("AI_INSTRUCTIONS.md (get_instructions)", ai_instructions),
    ("CLAUDE.md bridge", lambda: _claude_md_bridge("demo")),
    ("MCP instructions= field", _mcp_instructions),
] + [
    (f.name if f.parent == _REPO else f"docs/{f.name}",
     lambda f=f: f.read_text(encoding="utf-8"))
    for f in _doc_files()
]


@pytest.mark.parametrize("surface,getter", _SURFACES, ids=[s for s, _ in _SURFACES])
def test_every_call_shown_uses_the_tools_real_arguments(surface, getter):
    """No surface may show a tool being called with an argument it does not have."""
    text = getter()
    wrong = []
    for tool, params in _tool_params().items():
        for name in _argument_names_shown(text, tool):
            if name not in params:
                wrong.append(f"{tool}({name}) — real arguments: {params or 'none'}")
    assert not wrong, f"{surface} shows calls that fail validation: {wrong}"


def _required_params() -> dict[str, set[str]]:
    """{tool name: the arguments its schema requires}."""
    import asyncio

    from hivemind import mcp_server

    return {
        tool.name: set((getattr(tool, "inputSchema", None) or tool.input_schema).get("required", []))
        for tool in asyncio.run(mcp_server.mcp.list_tools())
    }


@pytest.mark.parametrize("surface,getter", _SURFACES, ids=[s for s, _ in _SURFACES])
def test_every_call_shown_passes_the_tools_required_arguments(surface, getter):
    """The other half: `search_events()` named no wrong argument, so the sweep
    above passed it — but `query` is required and the call fails validation.
    A literal argument (`precheck_file('index.html')`) fills one positionally."""
    import re

    text = getter()
    missing = []
    for tool, required in _required_params().items():
        if not required:
            continue
        for call in re.finditer(rf"(?<![\w.]){tool}\(([^()]*)\)", text):
            args = _split_args(call.group(1))
            named = set(_argument_names_shown(f"{tool}({call.group(1)})", tool))
            literals = len(args) - len(named)
            if len(required - named) > literals:
                missing.append(f"{call.group(0)} — requires {sorted(required)}")
    assert not missing, f"{surface} shows calls missing a required argument: {missing}"


def test_every_runtime_surface_shows_a_call():
    """The sweep above passes vacuously if a surface stops showing calls.

    The rules show precheck_file; the bridge and the server instructions only
    send the agent to start_session, so that is the call they must show.
    """
    rules, bridge, server = (getter() for _, getter in _SURFACES[:3])
    assert _argument_names_shown(rules, "precheck_file"), (
        "AI_INSTRUCTIONS.md never shows how to call precheck_file"
    )
    assert _argument_names_shown(bridge, "start_session") == ["project"], (
        "the bridge does not show start_session called with the project"
    )
    assert "start_session()" in server, "the server instructions never name start_session()"


def test_the_call_scanner_reads_names_not_values():
    shown = _argument_names_shown(
        'record_attempt(summary, outcome="failed") then record_fix(summary, '
        'issue_id="<issue_id>") and precheck_file(\'index.html\') '
        'and get_issue(id) and search_events(query="a, b=c")',
        "record_attempt",
    )
    assert shown == ["summary", "outcome"]
    assert _argument_names_shown("precheck_file('index.html')", "precheck_file") == []
    assert _argument_names_shown("get_issue(id)", "get_issue") == ["id"]
    assert _argument_names_shown('search_events(query="a, b=c")', "search_events") == ["query"]
    assert _argument_names_shown("get_summary()", "get_summary") == []


def test_supersedes_guidance_says_what_it_does_to_the_summary():
    """Knowing the argument exists is not enough — it must say why to use it."""
    text = ai_instructions().lower()
    assert "append-only" in text
    assert "summary.md" in text
    # the actual call shape, in both flavours
    assert "supersedes=" in text or "--supersedes" in text


# The length limits are stated where the agent writes a record, in each write
# tool's `summary` description, and not again in AI_INSTRUCTIONS.md.
def test_every_write_tool_states_its_record_length():
    import asyncio

    from hivemind import mcp_server

    limits = {
        "log_issue": TITLE_CHARS,
        "record_attempt": RECORD_CHARS,
        "record_fix": RECORD_CHARS,
        "add_decision": RECORD_CHARS,
        "add_note": RECORD_CHARS,
    }
    descriptions = {
        tool.name: tool.input_schema["properties"]["summary"]["description"]
        for tool in asyncio.run(mcp_server.mcp.list_tools())
        if tool.name in limits
    }
    missing = [
        tool for tool, limit in limits.items()
        if f"under {limit} characters" not in descriptions[tool]
    ]
    assert not missing, f"no length limit in the summary description of {missing}"


def test_the_three_surfaces_agree_about_the_session_start_order():
    for name, text in (("bridge", _claude_md_bridge("demo")),
                       ("instructions=", _mcp_instructions())):
        assert "start_session(" in text, f"{name} does not name start_session()"
        assert '"HiveMind brief for ' in text, (
            f"{name} does not say a HiveMind brief already does the session start"
        )
        assert "1. `get_instructions" not in text and "1. get_instructions" not in text, (
            f"{name} still lists the old session-start trio"
        )


# ── the rules: one short text, loaded once per session ──────────────────────

def test_the_rules_cover_what_changes_behaviour():
    """Shorter must not mean missing: each of these changes what an agent does."""
    text = ai_instructions()
    for needed in (
        "One project per conversation",        # never mix projects
        "precheck_file(file_path)",            # check a file's history first...
        "HiveMind brief",                      # ...unless the edit hook shows it
        "edit hook",
        "log_issue(", "record_attempt(", "record_fix(", "add_decision(", "add_note(",
        "supersedes=",                         # retire a replaced decision
        "purpose.md", "plan.md",               # the two files edited by hand
        "get_project_map(", "find_symbol(", "who_uses(",  # ask the code map, not the code
        "Never edit the other files",
    ):
        assert needed in text, f"AI_INSTRUCTIONS.md no longer says {needed!r}"


def test_the_rules_carry_no_setup_mode_or_shouting():
    """Setup is the checklist start_session shows while setup is pending."""
    text = ai_instructions()
    for gone in ("Setup Mode", "MANDATORY", "not optional", "FAR cheaper"):
        assert gone not in text, f"AI_INSTRUCTIONS.md still says {gone!r}"


def test_what_every_session_loads_stays_small():
    """About 3,000 tokens of guidance used to load in every session.

    Counted: the server instructions as a server with no project shows them
    (the longer form), the fixed part of start_session (the rules and the two
    lines around them), and the bridge block. Not counted: the project's own
    memory, and the setup checklist, which shows once.
    """
    from hivemind import mcp_server
    from hivemind.session_start import MAP_POINTER, SESSION_START_DONE

    server = mcp_server.mcp.instructions or ""
    if not mcp_server.GLOBAL_MODE:
        server += mcp_server._GLOBAL_INSTRUCTIONS
    start = "\n\n".join([SESSION_START_DONE, ai_instructions(), MAP_POINTER])
    bridge = _claude_md_bridge("checkout-api")
    total = _tokens(server) + _tokens(start) + _tokens(bridge)
    assert total < 1000, (
        f"agent guidance is {total} tokens per session (server {_tokens(server)}, "
        f"start_session {_tokens(start)}, bridge {_tokens(bridge)}); keep it under 1,000"
    )


# ── a retired decision must not resurface anywhere an agent reads ───────────
#
# Caught in Antigravity: summary.md correctly showed one decision while
# get_context handed the model both — the retired one and its replacement,
# with equal timestamps and nothing to distinguish them. A model could do
# everything right and still be told two contradictory things, which is the
# exact failure superseding exists to prevent.

def _decisions(tmp_path):
    """A retired decision and the one that replaced it.

    Timestamps are relative: generate_context scores on a 30-day recency
    window, so fixed dates silently fall out of scope and the test passes for
    the wrong reason — an empty context contains no retired decision either.
    """
    from datetime import datetime, timedelta, timezone

    from hivemind.models import Event

    now = datetime.now(timezone.utc)
    stamp = lambda days: (now - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")

    old = Event(id="evt_old", type="decision", timestamp=stamp(3),
                summary="Use Python http.server for the web UI",
                location="src/api/routes.py:1")
    new = Event(id="evt_new", type="decision", timestamp=stamp(1),
                summary="Switch to TypeScript for the web UI",
                location="src/api/routes.py:1", supersedes="evt_old")
    return [old, new]


def test_get_context_drops_a_superseded_decision(tmp_path):
    from hivemind.commands.context import generate_context
    from hivemind.storage import initialize

    initialize(tmp_path)          # generate_context reads the project's own dir
    md = generate_context(_decisions(tmp_path), token_budget=2000, root=tmp_path)["markdown"]

    assert "TypeScript" in md, "the current decision must survive"
    assert "http.server" not in md, "the retired decision was presented as current"


def test_precheck_does_not_warn_from_a_retired_event(tmp_path):
    """Warning off an approach someone explicitly retired is worse than silence."""
    from hivemind.commands.precheck import _events_for_file

    live = _events_for_file("src/api/routes.py", _decisions(tmp_path))

    assert [e.id for e in live] == ["evt_new"]


def test_every_agent_facing_surface_filters_superseded():
    """Five surfaces filtered; context and precheck did not. Pin all of them."""
    import inspect

    from hivemind import summary as summary_mod
    from hivemind.commands import brief, context, export, precheck, search

    for mod in (summary_mod, brief, context, export, precheck, search):
        assert "superseded_ids" in inspect.getsource(mod), (
            f"{mod.__name__} does not filter retired events"
        )


# ── the bridge must reach clients that do not read CLAUDE.md ────────────────
#
# Antigravity never reads CLAUDE.md — a user reported copying the block into
# AGENTS.md by hand to make HiveMind work at all (#14). AGENTS.md is a
# cross-tool convention, not an Antigravity one, so both files are written
# always rather than on detection: hm init runs once and the choice of client
# comes later.

def test_init_writes_the_bridge_to_both_rule_files(tmp_path, monkeypatch):
    from conftest import set_fake_home
    from hivemind.commands.init import run as init_run

    set_fake_home(monkeypatch, tmp_path / "home")
    monkeypatch.setenv("HIVEMIND_HOME", str(tmp_path / "pm"))
    project = tmp_path / "checkout-api"
    project.mkdir()
    monkeypatch.chdir(project)
    init_run(root=project, bridge=True)  # the block is opt-in in HiveMind

    for name in ("CLAUDE.md", "AGENTS.md"):
        text = (project / name).read_text(encoding="utf-8")
        assert "## HiveMind" in text, f"{name} has no bridge"
        assert "checkout-api" in text, f"{name} does not name the project"


def test_both_rule_files_say_exactly_the_same_thing(tmp_path, monkeypatch):
    """Two copies that can drift are worse than one that is missing."""
    from conftest import set_fake_home
    from hivemind.commands.init import (
        _CLAUDE_MD_BRIDGE_END,
        _CLAUDE_MD_BRIDGE_START,
        run as init_run,
    )

    set_fake_home(monkeypatch, tmp_path / "home")
    monkeypatch.setenv("HIVEMIND_HOME", str(tmp_path / "pm"))
    project = tmp_path / "app"
    project.mkdir()
    monkeypatch.chdir(project)
    init_run(root=project, bridge=True)  # the block is opt-in in HiveMind

    def block(name):
        t = (project / name).read_text(encoding="utf-8")
        return t[t.index(_CLAUDE_MD_BRIDGE_START):t.index(_CLAUDE_MD_BRIDGE_END)]

    assert block("CLAUDE.md") == block("AGENTS.md")


def test_an_existing_agents_md_is_preserved(tmp_path, monkeypatch):
    """Users already have AGENTS.md files. Do not clobber them."""
    from conftest import set_fake_home
    from hivemind.commands.init import run as init_run

    set_fake_home(monkeypatch, tmp_path / "home")
    monkeypatch.setenv("HIVEMIND_HOME", str(tmp_path / "pm"))
    project = tmp_path / "app"
    project.mkdir()
    (project / "AGENTS.md").write_text("# House rules\n\nAlways run the tests.\n")
    monkeypatch.chdir(project)
    init_run(root=project, bridge=True)  # the block is opt-in in HiveMind

    text = (project / "AGENTS.md").read_text(encoding="utf-8")
    assert "Always run the tests." in text, "existing content was destroyed"
    assert "## HiveMind" in text


def test_re_running_init_does_not_duplicate_the_block(tmp_path, monkeypatch):
    from conftest import set_fake_home
    from hivemind.commands.init import _CLAUDE_MD_BRIDGE_START, run as init_run

    set_fake_home(monkeypatch, tmp_path / "home")
    monkeypatch.setenv("HIVEMIND_HOME", str(tmp_path / "pm"))
    project = tmp_path / "app"
    project.mkdir()
    monkeypatch.chdir(project)
    init_run(root=project, bridge=True)  # the block is opt-in in HiveMind
    init_run(root=project, bridge=True)  # the block is opt-in in HiveMind

    for name in ("CLAUDE.md", "AGENTS.md"):
        text = (project / name).read_text(encoding="utf-8")
        assert text.count(_CLAUDE_MD_BRIDGE_START) == 1, f"{name} has a duplicate block"


def test_instructions_do_not_tell_the_agent_to_list_projects_first():
    """We were telling it to, then counting the call as waste."""
    from hivemind.mcp_server import _GLOBAL_INSTRUCTIONS

    text = _GLOBAL_INSTRUCTIONS.lower()
    assert "list_projects only if a call fails" in text
    assert "ask the user; do not guess" in text
