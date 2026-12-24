"""Two projects side by side, alpha and beta: nothing of beta reaches alpha.

The owner works for competing clients, so the failure guarded against here is
a quiet one: a call that works, but reads or writes the wrong project. Each
project holds text no other has (ALPHA / BETA below). Every test checks that
beta's text never comes back through alpha, and that beta's memory files are
not changed, or not even opened.

Covered elsewhere, and not repeated:
- test_global_mcp.py: the resolver's rules; a session bound to the first
  project it names; a bound session refusing to read or write another;
  list_projects unbound (names, no paths) and bound by name.
- test_session_switch.py: /clear and /resume moving the binding; the edit
  hook for a bound conversation, one with no project, and a folder session.
- test_edit_hook.py: one patch touching files of two projects.
"""
from __future__ import annotations

import asyncio
import json
import os
import queue
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

import pytest
from typer.testing import CliRunner

import _audit
from conftest import set_fake_home
from hivemind import claude_memory, session_marker
from hivemind.cli import app
from hivemind.edit_hook import run as hook_run
from hivemind.models import Event
from hivemind.storage import append_event, initialize, read_events
from hivemind.summary import regenerate_summary

ALPHA = "alpha-only-3c1d"
BETA = "beta-only-7f3a"
runner = CliRunner()

# Sample values for the required arguments of every MCP tool. A tool added
# later with an argument not listed here gets a value by its JSON type.
SAMPLES = {
    "summary": "probe from the isolation test",
    "file_path": "src/app.py",
    "file_paths": ["src/app.py"],
    "query": BETA.rsplit("-", 1)[1],  # a piece of beta's text; replies echo it
    "issue_id": "0001",
    "outcome": "failed",
    "location": "src/app.py",
}
BY_TYPE = {"string": "probe", "array": ["probe"], "integer": 1, "number": 1, "boolean": False}


def make_project(root: Path, marker: str) -> Path:
    (root / "src").mkdir(parents=True)
    (root / "src" / "app.py").write_text("x = 1\n", encoding="utf-8")
    initialize(root)  # creates .hivemind/ and registers the project
    for event in (
        Event(type="issue", issue_id="0001", summary=f"{marker} login bug", location="src/app.py"),
        Event(type="attempt", issue_id="0001", outcome="failed", summary=f"{marker} tried a lock", location="src/app.py"),
        Event(type="decision", summary=f"{marker} decision", location="src/app.py"),
        Event(type="note", summary=f"{marker} note"),
    ):
        append_event(event, root)
    memory = root / ".hivemind"
    (memory / "purpose.md").write_text(f"# Purpose — {root.name}\n\n{marker} purpose\n", encoding="utf-8")
    (memory / "plan.md").write_text(f"# Plan\n\n## Active plans\n- [ ] {marker} plan item\n", encoding="utf-8")
    regenerate_summary(root)
    return root


@pytest.fixture
def projects(tmp_path, monkeypatch):
    set_fake_home(monkeypatch, tmp_path / "home")
    temp = tmp_path / "tmp"
    temp.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(temp))
    monkeypatch.chdir(tmp_path)  # a neutral folder, inside neither project
    return make_project(tmp_path / "alpha", ALPHA), make_project(tmp_path / "beta", BETA)


def snapshot(root: Path) -> dict[str, bytes]:
    memory = root / ".hivemind"
    return {p.relative_to(memory).as_posix(): p.read_bytes() for p in sorted(memory.rglob("*")) if p.is_file()}


def under(paths: list[str], root: Path) -> list[str]:
    prefix = _audit.norm(root)
    return [p for p in paths if p == prefix or p.startswith(prefix + os.sep)]


@pytest.fixture
def server():
    import hivemind.mcp_server as module

    return module


def tools(server) -> list:
    return asyncio.run(server.mcp.list_tools())


def schema(tool) -> dict:
    # mcp 2.x names it input_schema; 1.x, inputSchema
    return getattr(tool, "input_schema", None) or getattr(tool, "inputSchema", None) or {}


def arguments(tool) -> dict:
    properties = schema(tool).get("properties", {})
    args = {}
    for name in schema(tool).get("required") or []:
        if name != "project":
            args[name] = SAMPLES.get(name, BY_TYPE.get(properties.get(name, {}).get("type"), "probe"))
    return args


def assert_cannot_reach_beta(server, alpha: Path, beta: Path) -> None:
    """Every tool, naming beta three ways, is refused; nothing of beta leaks or changes."""
    before_alpha, before_beta = snapshot(alpha), snapshot(beta)
    checked = []
    for tool in tools(server):
        if "project" not in schema(tool).get("properties", {}):
            continue
        for ref in ("beta", "BETA", str(beta)):
            reply = getattr(server, tool.name)(**arguments(tool), project=ref)
            assert "bound to 'alpha'" in reply, (tool.name, ref, reply)
            assert BETA not in reply, (tool.name, ref)
        checked.append(tool.name)
    assert {"start_session", "search_events", "add_note", "log_issue", "get_issue"} <= set(checked)
    assert snapshot(alpha) == before_alpha  # a refused call writes nowhere
    assert snapshot(beta) == before_beta

    # Calls that name no project serve alpha, and never beta.
    for tool in tools(server):
        reply = getattr(server, tool.name)(**arguments(tool))
        assert BETA not in reply, (tool.name, reply)
    for name in ("precheck_file", "precheck_files"):
        path = str(beta / "src" / "app.py")
        reply = getattr(server, name)(**({"file_path": path} if name == "precheck_file" else {"file_paths": [path]}))
        assert BETA not in reply
    assert ALPHA in server.get_issue(issue_id="0001")
    assert ALPHA in server.search_events(query="login bug")
    assert snapshot(beta) == before_beta


# ── MCP: pinned and bound by name ────────────────────────────────────────


def test_a_session_bound_by_name_cannot_reach_the_other_project(projects, server):
    alpha, beta = projects
    assert ALPHA in server.start_session(project="alpha")

    assert_cannot_reach_beta(server, alpha, beta)


def test_a_pinned_session_cannot_reach_the_other_project(projects, server, monkeypatch):
    alpha, beta = projects
    monkeypatch.setattr(server, "_PINNED", True)
    monkeypatch.setattr(server, "_PROJECT_ROOT", alpha)

    assert_cannot_reach_beta(server, alpha, beta)


@pytest.mark.parametrize("pinned", [True, False])
def test_list_projects_in_a_bound_session_shows_only_that_project(projects, server, monkeypatch, pinned):
    alpha, _ = projects
    if pinned:
        monkeypatch.setattr(server, "_PINNED", True)
        monkeypatch.setattr(server, "_PROJECT_ROOT", alpha)
    else:
        server.current_project(project="alpha")

    out = server.list_projects()

    assert "bound to one project: alpha" in out
    assert "beta" not in out.replace(str(alpha), "").lower()


class StdioServer:
    """A real `hm-mcp --root <project>` process, spoken to over stdio."""

    def __init__(self, root: Path, home: Path):
        src = str(Path(__file__).resolve().parents[1] / "src")
        env = {**os.environ, "HOME": str(home), "USERPROFILE": str(home)}
        env["PYTHONPATH"] = src + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
        self.proc = subprocess.Popen(
            [sys.executable, "-m", "hivemind.mcp_server", "--root", str(root)],
            cwd=root.parent, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, text=True, encoding="utf-8", errors="replace",
        )
        self.lines: queue.Queue[str] = queue.Queue()
        self.pump = threading.Thread(target=self._pump, daemon=True)
        self.pump.start()
        self.next_id = 1
        self.request("initialize", {
            "protocolVersion": "2024-11-05", "capabilities": {},
            "clientInfo": {"name": "isolation-test", "version": "0"},
        })
        self.send({"jsonrpc": "2.0", "method": "notifications/initialized"})

    def _pump(self) -> None:
        for line in self.proc.stdout:
            self.lines.put(line)

    def send(self, message: dict) -> None:
        self.proc.stdin.write(json.dumps(message) + "\n")
        self.proc.stdin.flush()

    def request(self, method: str, params: dict, timeout: float = 60) -> dict:
        self.next_id += 1
        wanted = self.next_id
        self.send({"jsonrpc": "2.0", "id": wanted, "method": method, "params": params})
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                payload = json.loads(self.lines.get(timeout=0.2))
            except (queue.Empty, ValueError):
                continue
            if payload.get("id") == wanted:
                return payload
        pytest.fail(f"{method} got no answer in {timeout}s")

    def call(self, name: str, **arguments) -> str:
        reply = self.request("tools/call", {"name": name, "arguments": arguments})
        return "\n".join(part.get("text", "") for part in reply["result"]["content"])

    def close(self) -> None:
        try:
            self.proc.stdin.close()  # end of input: the server stops by itself
        except OSError:
            pass
        try:
            self.proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait(timeout=10)
        self.pump.join(timeout=10)  # it ends at the end of the server's output
        self.proc.stdout.close()


def test_a_real_pinned_server_refuses_the_other_project(projects, tmp_path):
    alpha, beta = projects
    before = snapshot(beta)
    served = StdioServer(alpha, tmp_path / "home")
    try:
        refused = [
            served.call("search_events", query=BETA, project="beta"),
            served.call("get_summary", project=str(beta)),
            served.call("add_note", summary="written from alpha's server", project="beta"),
            served.call("log_issue", summary="written from alpha's server", project="beta"),
        ]
        own_summary = served.call("get_summary")
        own_search = served.call("search_events", query="login bug")
        listing = served.call("list_projects")
    finally:
        served.close()

    for reply in refused:
        assert "bound to 'alpha'" in reply and BETA not in reply
    assert ALPHA in own_summary and BETA not in own_summary
    assert ALPHA in own_search and BETA not in own_search
    assert "bound to one project: alpha" in listing
    assert "beta" not in listing.replace(str(alpha), "").lower()
    assert snapshot(beta) == before
    assert "written from alpha's server" not in (alpha / ".hivemind" / "events.jsonl").read_text(encoding="utf-8")


# ── the edit hook ────────────────────────────────────────────────────────


def _lessons(payload: dict) -> str:
    output = hook_run(payload)
    return json.loads(output)["hookSpecificOutput"]["additionalContext"] if output else ""


def test_a_conversation_bound_to_alpha_sees_nothing_of_beta_even_from_betas_folder(projects):
    alpha, beta = projects
    session_marker.bind("iso-1", alpha)

    def edit(path: Path) -> dict:
        return {"session_id": "iso-1", "cwd": str(beta), "tool_name": "Edit", "tool_input": {"file_path": str(path)}}

    assert _lessons(edit(beta / "src" / "app.py")) == ""
    own = _lessons(edit(alpha / "src" / "app.py"))
    assert ALPHA in own and BETA not in own
    # the control: a conversation with no binding, in beta's folder, does see them
    unbound = {**edit(beta / "src" / "app.py"), "session_id": "iso-unbound"}
    assert BETA in _lessons(unbound)


def test_session_start_in_alphas_folder_names_only_alpha(projects):
    alpha, _ = projects

    output = hook_run({"hook_event_name": "SessionStart", "session_id": "iso-2", "source": "startup", "cwd": str(alpha)})

    context = json.loads(output)["hookSpecificOutput"]["additionalContext"]
    assert "HiveMind brief for alpha" in context and ALPHA in context
    assert "beta" not in context.lower()


# ── search ───────────────────────────────────────────────────────────────


def test_search_in_alpha_never_returns_betas_events(projects, monkeypatch, server):
    alpha, _ = projects
    monkeypatch.chdir(alpha)

    assert runner.invoke(app, ["search", BETA]).output.splitlines()[0] == "No matches."
    found = runner.invoke(app, ["search", "login bug"]).output
    assert ALPHA in found and BETA not in found
    assert ALPHA in server.search_events(query="login bug")
    assert "No events match" in server.search_events(query=BETA)


def test_a_project_nested_in_another_keeps_its_own_search(projects, monkeypatch):
    alpha, _ = projects
    inner = make_project(alpha / "vendor" / "inner", "inner-only-91ab")

    monkeypatch.chdir(alpha)
    from_alpha = runner.invoke(app, ["search", "login bug"]).output
    monkeypatch.chdir(inner / "src")
    from_inner = runner.invoke(app, ["search", "login bug"]).output

    assert ALPHA in from_alpha and "inner-only-91ab" not in from_alpha
    assert "inner-only-91ab" in from_inner and ALPHA not in from_inner


# ── export, import and the memory commands ───────────────────────────────


def test_export_reads_and_writes_only_alpha(projects, monkeypatch):
    alpha, beta = projects
    before = snapshot(beta)
    monkeypatch.chdir(alpha)

    with _audit.watch() as seen:
        as_json = runner.invoke(app, ["export", "--format", "json"])
        as_md = runner.invoke(app, ["export", "--format", "md"])
        block = runner.invoke(app, ["export"])

    for result in (as_json, as_md, block):
        assert result.exit_code == 0, result.output
    assert ALPHA in as_json.stdout and BETA not in as_json.stdout
    assert ALPHA in as_md.stdout and BETA not in as_md.stdout
    assert json.loads(as_json.stdout)["project"] == "alpha"
    assert ALPHA in (alpha / "CLAUDE.md").read_text(encoding="utf-8")
    assert BETA not in (alpha / "CLAUDE.md").read_text(encoding="utf-8")
    assert not (beta / "CLAUDE.md").exists()
    assert under(seen.opened + seen.listed + seen.written, beta) == []
    assert _audit.norm(alpha / ".hivemind" / "events.jsonl") in seen.opened  # the watch works
    assert snapshot(beta) == before


def test_the_claude_memory_import_reads_only_alphas_memory(projects, monkeypatch, tmp_path):
    alpha, beta = projects
    home = tmp_path / "home"
    folders = {}
    for root, marker in ((alpha, ALPHA), (beta, BETA)):
        folder = home / ".claude" / "projects" / claude_memory.encode(str(root.resolve())) / "memory"
        folder.mkdir(parents=True)
        (folder / "learned.md").write_text(f"# Learned\n{marker} remembered by Claude\n", encoding="utf-8")
        folders[root] = folder
    before = snapshot(beta)
    monkeypatch.chdir(alpha)

    with _audit.watch() as seen:
        result = runner.invoke(app, ["import", "claude-memory", "--apply"])

    assert result.exit_code == 0, result.output
    text = (alpha / ".hivemind" / "events.jsonl").read_text(encoding="utf-8")
    assert f"{ALPHA} remembered by Claude" in text and BETA not in text
    assert under(seen.opened + seen.listed, folders[beta].parent) == []
    assert _audit.norm(folders[alpha] / "learned.md") in seen.opened  # the watch works
    assert under(seen.opened + seen.listed + seen.written, beta) == []
    assert snapshot(beta) == before


def test_forget_and_edit_in_alpha_leave_beta_alone(projects, monkeypatch):
    alpha, beta = projects
    before = snapshot(beta)
    note = next(e for e in read_events(alpha) if e.type == "note")
    decision = next(e for e in read_events(alpha) if e.type == "decision")
    monkeypatch.chdir(alpha)

    with _audit.watch() as seen:
        assert runner.invoke(app, ["forget", note.id, "--yes"]).exit_code == 0
        assert runner.invoke(app, ["edit", decision.id, "--summary", "alpha decision, corrected"]).exit_code == 0

    assert under(seen.opened + seen.listed + seen.written, beta) == []
    assert snapshot(beta) == before
    # an id from beta cannot be forgotten from alpha: it is not in alpha's log
    beta_note = next(e for e in read_events(beta) if e.type == "note")
    refused = runner.invoke(app, ["forget", beta_note.id, "--yes"])
    assert refused.exit_code == 1 and "No event matches" in refused.output
    assert snapshot(beta) == before


# ── the home folder is never a project ───────────────────────────────────


@pytest.fixture
def machine_home(tmp_path, monkeypatch):
    """A fake home whose .hivemind/ is HiveMind's own folder, as on a real computer."""
    home = tmp_path / "home"
    (home / ".hivemind").mkdir(parents=True)
    set_fake_home(monkeypatch, home)
    monkeypatch.delenv("HIVEMIND_HOME")
    (home / ".hivemind" / "projects.json").write_text("[]", encoding="utf-8")
    return home


def test_the_home_folder_cannot_be_registered(machine_home):
    from hivemind.project_registry import RegistryError, load_registry, register

    result = runner.invoke(app, ["project", "register", str(machine_home)])

    assert result.exit_code == 1
    assert "HiveMind's own folder" in result.output
    with pytest.raises(RegistryError):
        register(machine_home)
    assert load_registry().projects == ()


def test_a_scan_of_the_home_folder_skips_its_hivemind_folder(machine_home):
    work = machine_home / "work" / "alpha"
    work.mkdir(parents=True)
    initialize(work)

    result = runner.invoke(app, ["project", "scan", str(machine_home), "--depth", "3"])

    assert result.exit_code == 0, result.output
    from hivemind.project_registry import load_registry

    assert [r.path for r in load_registry().projects] == [work.resolve()]
    assert f"+ {machine_home}\n" not in result.output


def test_init_refuses_a_folder_whose_hivemind_is_hiveminds_own(tmp_path, monkeypatch):
    holder = tmp_path / "elsewhere"
    (holder / ".hivemind").mkdir(parents=True)
    monkeypatch.setenv("HIVEMIND_HOME", str(holder / ".hivemind"))
    monkeypatch.chdir(holder)

    result = runner.invoke(app, ["init", "--no-hooks", "--yes"])

    assert result.exit_code == 1
    assert "holds HiveMind's own folder" in result.output
    assert not (holder / ".hivemind" / "config.toml").exists()
    assert not (holder / ".hivemind" / "events.jsonl").exists()
