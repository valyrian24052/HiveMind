"""Shared test fixtures.

Isolate the cross-project registry (and any $HIVEMIND_HOME-scoped state) into a
per-test temp dir, so tests that run `hm init` never write to the real user
registry at ~/.hivemind/projects.json.
"""
import os
import tempfile

import pytest

# HiveMind: dev/ sits inside a folder that has its own project memory.
# mcp_server pins its project at import time by walking up from the cwd, so
# importing it from dev/ pinned that real project, and tests wrote events
# into it. Import it once from an empty folder, as upstream CI effectively does.
_cwd = os.getcwd()
os.chdir(tempfile.mkdtemp(prefix="pm-neutral-"))
try:
    import hivemind.mcp_server  # noqa: F401
finally:
    os.chdir(_cwd)


@pytest.fixture(autouse=True)
def _isolate_hivemind_home(tmp_path_factory, monkeypatch):
    # Use a SEPARATE temp dir (not the test's own tmp_path), so a test that
    # chdir()s into its workdir doesn't see the registry home as a subfolder —
    # folder auto-detection would otherwise pick it up and change init output.
    home = tmp_path_factory.mktemp("pmhome")
    monkeypatch.setenv("HIVEMIND_HOME", str(home))
    # Claude Code's user settings (claude_redirect.ensure_user) are read and
    # written through $CLAUDE_CONFIG_DIR: never the developer's real ones.
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path_factory.mktemp("claudecfg")))


@pytest.fixture(autouse=True)
def _unbound_mcp_server(monkeypatch):
    # HiveMind binds the MCP server process to the first project a call
    # resolves. Tests share one process, so start each one unbound; otherwise
    # a binding made in one test would refuse every other test's project.
    import hivemind.mcp_server as server

    monkeypatch.setattr(server, "_PROJECT_ROOT", None)
    # Run from inside a Claude Code session, the test process inherits that
    # session's id and process id. Clear them, and the conversation state the
    # server read at import, so no test follows the real session's markers.
    monkeypatch.delenv("CLAUDE_PID", raising=False)
    monkeypatch.delenv("CLAUDE_CODE_SESSION_ID", raising=False)
    monkeypatch.setattr(server, "_ENV_SESSION", None)
    monkeypatch.setattr(server, "_ANCESTORS", [])
    monkeypatch.setattr(server, "_BOUND_SESSION", None)
    monkeypatch.setattr(server, "_MARKER_SEEN", False)
    # Which conversations asked the code map, and the maps one process keeps.
    monkeypatch.setattr(server, "_MAP_ASKED", set())
    monkeypatch.setattr(server, "_HINTS_SHOWN", server.defaultdict(int))
    monkeypatch.setattr(server, "_LAST_HINT", {})
    from hivemind import code_map

    code_map.forget_cache()


@pytest.fixture(autouse=True)
def _no_real_claude_and_no_prompts(monkeypatch):
    # `hm init` connects Claude Code by running `claude mcp add`. No test may
    # reach the real CLI: it would add ~/.claude.json entries for temporary
    # folders. Tests of the connection put a fake back. Prompts are off too,
    # whatever pytest's stdin looks like; tests of prompting turn them on.
    from hivemind import cold_start

    monkeypatch.setenv("HM_NO_CLIENT_SETUP", "1")  # reaches child processes too
    # Claude Code's version, for the hooks that need a recent one, without
    # running `claude --version`.
    monkeypatch.setenv("HIVEMIND_CLAUDE_VERSION", "2.1.356")
    monkeypatch.setattr(cold_start, "find_claude", lambda: None)
    monkeypatch.setattr(cold_start, "interactive", lambda: False)


def set_fake_home(monkeypatch, path) -> None:
    """Point Path.home() at `path` on every platform.

    Tests used to set $HOME alone. Windows ignores it — Path.home() reads
    %USERPROFILE% there — so the fixture home was silently unused and the real
    profile got scanned instead, which fails on a developer's machine and would
    scan their actual disk in CI. Setting both keeps one call site portable.
    """
    monkeypatch.setenv("HOME", str(path))
    monkeypatch.setenv("USERPROFILE", str(path))
