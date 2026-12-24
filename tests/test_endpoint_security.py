"""What HiveMind does on the computer it runs on: network, programs, files.

The checks an endpoint-security review asks for, run against the real code:

- HiveMind makes no network connection. The dashboard listens on 127.0.0.1
  only, and only while `hm dashboard` runs.
- It leaves no program running unless asked to (`hm init --watch`).
- It writes in the project's .hivemind/, in ~/.hivemind/ (the project list,
  settings.toml, the hooks' per-conversation files in sessions/), in the
  repo's git hooks and, when it registers an assistant, in that assistant's
  config file. `hm check` writes nothing.

The assistants are fakes: no real `claude` or `codex` ever starts. The home
folder is a fake one too.
"""
from __future__ import annotations

import ast
import asyncio
import contextlib
import errno
import http.client
import os
import re
import shutil
import socket
import subprocess
import tempfile
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest
import typer
from typer.testing import CliRunner

import _audit
import hivemind
from conftest import set_fake_home
from hivemind import assistants, claude_memory, claude_redirect, cold_start
from hivemind.cli import app
from hivemind.commands import agent_hooks, agent_setup
from hivemind.commands import dashboard as dashboard_command
from hivemind.commands import setup as hm_setup
from hivemind.commands import watch as watch_command
from hivemind.edit_hook import run as hook_run
from hivemind.models import Event
from hivemind.storage import append_event, initialize, read_events

runner = CliRunner()
LOCAL_HOSTS = ("127.0.0.1", "::1", "localhost", "")
DETACHING = getattr(subprocess, "DETACHED_PROCESS", 0x8) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x200)
# Libraries that talk to other computers. HiveMind's own code imports none.
# (http.server is the dashboard's local server; webbrowser opens its page.)
NETWORK_CLIENTS = (
    "socket", "ssl", "urllib.request", "urllib3", "http.client", "requests", "httpx",
    "aiohttp", "ftplib", "smtplib", "poplib", "imaplib", "telnetlib", "nntplib",
    "xmlrpc.client", "websocket", "websockets", "grpc", "paramiko", "boto3", "botocore",
    "sentry_sdk", "posthog", "mixpanel", "segment", "opentelemetry",
)
SAMPLES = {
    "summary": "probe from the endpoint test", "file_path": "src/app.py",
    "file_paths": ["src/app.py"], "query": "login", "issue_id": "0001", "outcome": "failed",
}


# ── what the code did ────────────────────────────────────────────────────


def is_local(address: object) -> bool:
    if isinstance(address, (str, bytes)):  # a Unix socket file, not the network
        return True
    host = str(address[0]) if isinstance(address, tuple) and address else ""
    return host in LOCAL_HOSTS or host.startswith("127.")


def is_local_name(host: object) -> bool:
    if host is None:  # getaddrinfo(None, port): this computer's own addresses
        return True
    name = os.fsdecode(host) if isinstance(host, bytes) else str(host)
    return name in LOCAL_HOSTS or name.startswith("127.")


@contextlib.contextmanager
def no_network():
    """Refuse, and list, every connection or name lookup that leaves this computer."""
    refused: list[object] = []
    connect, connect_ex, lookup = socket.socket.connect, socket.socket.connect_ex, socket.getaddrinfo

    def guarded_connect(self, address):
        if not is_local(address):
            refused.append(address)
            raise ConnectionRefusedError(f"test: no network ({address!r})")
        return connect(self, address)

    def guarded_connect_ex(self, address):
        if not is_local(address):
            refused.append(address)
            return errno.ECONNREFUSED
        return connect_ex(self, address)

    def guarded_lookup(host, *args, **kwargs):
        if not is_local_name(host):
            refused.append(host)
            raise socket.gaierror(socket.EAI_NONAME, f"test: no network ({host!r})")
        return lookup(host, *args, **kwargs)

    with pytest.MonkeyPatch.context() as patch, _audit.watch() as seen:
        patch.setattr(socket.socket, "connect", guarded_connect)
        patch.setattr(socket.socket, "connect_ex", guarded_connect_ex)
        patch.setattr(socket, "getaddrinfo", guarded_lookup)
        yield refused
    # The audit hook also sees sockets that bypass the patched methods.
    refused.extend(address for address in seen.connects if not is_local(address))
    refused.extend(host for host in seen.lookups if not is_local_name(host))


@contextlib.contextmanager
def programs():
    """Watch the programs started, files written and threads left behind."""
    run = SimpleNamespace(started=[], attempts=0, threads=set(threading.enumerate()), seen=None)
    real = subprocess.Popen

    class Watched(real):
        def __init__(self, args, *rest, **kwargs):
            first = args[0] if isinstance(args, (list, tuple)) else str(args).split()[0]
            name = Path(os.fsdecode(first)).name.lower()
            if name.startswith(("claude", "codex")):
                raise AssertionError(f"the test was about to start a real {name}")
            run.attempts += 1
            super().__init__(args, *rest, **kwargs)
            run.started.append((self, kwargs))

    with pytest.MonkeyPatch.context() as patch, _audit.watch() as seen:
        run.seen = seen
        patch.setattr(subprocess, "Popen", Watched)
        yield run


def left_running(run, threads: bool = True) -> list[str]:
    problems = [f"still running: {proc.args!r}" for proc, _ in run.started if proc.poll() is None]
    problems += [
        f"detached: {proc.args!r}" for proc, kwargs in run.started
        if kwargs.get("start_new_session") or (kwargs.get("creationflags") or 0) & DETACHING
    ]
    if len(run.seen.processes) != run.attempts:
        problems.append(f"programs started other than through subprocess: {run.seen.processes!r}")
    if threads:
        problems += [
            f"thread left running: {t.name}" for t in threading.enumerate()
            if t not in run.threads and t.is_alive()
        ]
    return problems


def unexpected(written: list[str], trees: list[Path], exact: list[Path] = ()) -> list[str]:
    """Changed paths outside `trees` and not in `exact`, Python's caches aside."""
    roots = [_audit.norm(tree) for tree in trees]
    allowed = {_audit.norm(path) for path in exact}
    return sorted({
        path for path in written
        if "__pycache__" not in path and path not in allowed
        and not any(path == root or path.startswith(root + os.sep) for root in roots)
    })


def project_setup(repo: Path) -> tuple[list[Path], list[Path]]:
    """(trees, files) a project's own setup may write besides `.hivemind/`:
    the Claude Code setting that keeps its memory in the project, and the
    line that keeps that setting out of git, in the repo's own exclude file."""
    return [repo / ".claude"], [repo / ".git" / "info", repo / ".git" / "info" / "exclude"]


def edit_hook_cache(temp: Path) -> Path:
    owner = str(os.getuid()) if hasattr(os, "getuid") else "user"
    return temp / f"hm-edit-hook-{owner}"


def assistant_configs(home: Path) -> list[Path]:
    """What registering an assistant may write: its config files, their
    .hm-tmp and .hm-bak copies, and the folders that hold them."""
    files = [agent_setup.json_config_path(c) for c in agent_setup.CLIENTS if c not in ("claude-code", "codex")]
    files.append(agent_setup.codex_config_path())
    files += [agent_hooks.config_path(agent, None) for agent in agent_hooks.AGENTS]
    allowed: list[Path] = []
    for file in files:
        allowed += [file, file.with_name(file.name + ".hm-tmp"), file.with_name(file.name + ".hm-bak")]
        allowed += [folder for folder in file.parents if home in folder.parents]
    # Claude Code's user settings also get `autoMemoryDirectory` (scratch
    # memory outside projects), written through a per-process temporary file.
    user = claude_redirect.user_settings_path()
    allowed += [user, user.with_name(f"{user.name}.{os.getpid()}.hm-tmp")]
    return allowed


def fetched_from_the_web(html: str) -> list[str]:
    """Addresses a browser loads by itself to show the page; links to click aside."""
    found = re.findall(
        r"""<(?:script|img|iframe|link|source|video|audio)\b[^>]*?\b(?:src|href)\s*=\s*["']?((?:https?:)?//[^"'\s>]+)""",
        html, re.IGNORECASE,
    )
    found += re.findall(r"""(?:@import\s+|url\(\s*)["']?((?:https?:)?//[^"')\s]+)""", html, re.IGNORECASE)
    return [url for url in found if not re.match(r"(?:https?:)?//(?:127\.0\.0\.1|localhost)\b", url)]


def get(port: int, path: str) -> tuple[int, str]:
    # http.client, not urllib: urllib may send even a local request to a proxy.
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=60)
    try:
        connection.request("GET", path)
        response = connection.getresponse()
        return response.status, response.read().decode("utf-8")
    finally:
        connection.close()


# ── a computer with every assistant on it ────────────────────────────────


def git(repo: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True, stdin=subprocess.DEVNULL)


@pytest.fixture
def machine(tmp_path, monkeypatch):
    if shutil.which("git") is None:
        pytest.skip("git is not installed")
    home = tmp_path / "home"
    home.mkdir()
    set_fake_home(monkeypatch, home)
    monkeypatch.setenv("HIVEMIND_HOME", str(home / ".hivemind"))
    monkeypatch.setenv("APPDATA", str(home / "AppData" / "Roaming"))
    monkeypatch.setenv("LOCALAPPDATA", str(home / "AppData" / "Local"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(home / ".config"))
    monkeypatch.delenv("CODEX_HOME", raising=False)
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)  # the fake home's ~/.claude
    for name, value in (("NAME", "Test"), ("EMAIL", "test@example.invalid")):
        monkeypatch.setenv(f"GIT_AUTHOR_{name}", value)
        monkeypatch.setenv(f"GIT_COMMITTER_{name}", value)
    temp = tmp_path / "tmp"
    temp.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(temp))

    repo = tmp_path / "client-repo"
    (repo / "src").mkdir(parents=True)
    (repo / "src" / "app.py").write_text("def login():\n    return True\n", encoding="utf-8")
    (repo / "README.md").write_text("# Client app\n\nA small web app.\n", encoding="utf-8")
    (repo / "package.json").write_text('{"name": "client-app", "dependencies": {"express": "4"}}\n', encoding="utf-8")
    git(repo, "init", "-q")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "First version of the app")
    monkeypatch.chdir(repo)
    return SimpleNamespace(home=home, repo=repo, temp=temp)


def fake_assistants(monkeypatch, home: Path) -> list[list[str]]:
    """`claude` and `codex` that answer like the real ones and run nothing."""
    calls: list[list[str]] = []
    fakes = {"claude": str(home / "bin" / "claude"), "codex": str(home / "bin" / "codex")}

    def answer(argv):
        calls.append(list(argv))
        out = "[]" if list(argv[1:4]) == ["mcp", "list", "--json"] else ""
        return subprocess.CompletedProcess(argv, 0, stdout=out, stderr="")

    which = shutil.which
    monkeypatch.setattr(shutil, "which", lambda name, *a, **k: fakes.get(str(name)) or which(name, *a, **k))
    monkeypatch.setattr(cold_start, "find_claude", lambda: fakes["claude"])
    monkeypatch.setattr(cold_start, "_claude", lambda claude, root, *args: answer([claude, "mcp", *args]))
    monkeypatch.setattr(agent_setup, "_run", answer)
    # `hm init` connects the assistants through `hm setup` (commands/setup.py).
    # Client setup is on for these tests, against the fakes only.
    monkeypatch.delenv(assistants.GUARD, raising=False)
    monkeypatch.setattr(assistants, "find_claude", lambda: fakes["claude"])
    monkeypatch.setattr(assistants, "find_codex", lambda: fakes["codex"])
    monkeypatch.setattr(hm_setup, "_run", lambda argv, cwd=None: answer(argv))
    monkeypatch.setattr(hm_setup, "older_module_gone", lambda entry: True)
    monkeypatch.setattr(agent_setup, "ephemeral_install", lambda: False)
    monkeypatch.setattr(agent_hooks, "resolve_hook_binary", lambda: str(home / "bin" / "hm-edit-hook"))
    # A person at a terminal who says yes to the session hook.
    monkeypatch.setattr(cold_start, "interactive", lambda: True)
    monkeypatch.setattr(typer, "confirm", lambda *a, **k: True)
    return calls


def tool_arguments(tool) -> dict:
    schema = getattr(tool, "input_schema", None) or getattr(tool, "inputSchema", None) or {}
    args = {name: SAMPLES.get(name, "probe") for name in schema.get("required") or [] if name != "project"}
    if "issue_id" in schema.get("properties", {}):  # log_issue opens a second issue first
        args["issue_id"] = SAMPLES["issue_id"]
    return args


# ── hm init ──────────────────────────────────────────────────────────────


def test_init_with_every_assistant_stays_on_this_computer(machine, monkeypatch):
    calls = fake_assistants(monkeypatch, machine.home)
    daemon: list[object] = []
    monkeypatch.setattr(watch_command, "_run_as_daemon", lambda *a, **k: daemon.append(a))

    with no_network() as refused, programs() as run:
        result = runner.invoke(app, ["init", "--yes", "--agent", "claude-code", "--agent", "codex", "--agent", "cursor"])
        written_by_init = list(run.seen.written)
        checked = runner.invoke(app, ["check"])

    assert result.exit_code == 0, result.output
    assert checked.exit_code in (0, 1), checked.output  # 1 while something is left to do
    assert "Traceback" not in checked.output
    # hm check only reads: it writes nothing anywhere.
    assert sorted(set(run.seen.written) - set(written_by_init)) == []
    # The assistants really were registered, so the checks below saw it done.
    assert sum(call[1:3] == ["mcp", "add"] for call in calls) == 2  # claude, codex
    assert (machine.home / ".cursor" / "mcp.json").is_file()
    assert (machine.home / ".claude" / "settings.json").is_file()
    assert run.started  # git ran, and the checks saw it

    assert refused == []
    assert left_running(run) == []
    assert daemon == [] and not (machine.repo / ".hivemind" / "watch.pid").exists()
    assert run.seen.browsers == []
    trees, files = project_setup(machine.repo)
    assert unexpected(
        run.seen.written,
        trees=[machine.repo / ".hivemind", machine.home / ".hivemind", machine.repo / ".git" / "hooks", *trees],
        exact=assistant_configs(machine.home) + files,
    ) == []


# ── memory commands, MCP tools, the edit hook ────────────────────────────


def test_memory_commands_write_only_in_the_projects_memory(machine, monkeypatch):
    initialize(machine.repo)
    memory = machine.home / ".claude" / "projects" / claude_memory.encode(str(machine.repo.resolve())) / "memory"
    memory.mkdir(parents=True)
    (memory / "build.md").write_text("# Build\nRun the tests before a release.\n", encoding="utf-8")

    with no_network() as refused, programs() as run:
        for args in (
            ["note", "the queue is local"],
            ["log", "login fails", "--at", "src/app.py"],
            ["attempt", "tried a lock", "--failed", "--at", "src/app.py"],
            ["fix", "added a retry"],
            ["decision", "keep the queue local"],
            ["search", "queue"],
            ["export", "--format", "md"],
            ["export", "--format", "json"],
            ["import", "claude-memory", "--apply"],
        ):
            result = runner.invoke(app, args)
            assert result.exit_code == 0, (args, result.output)
        events = read_events(machine.repo)
        note = next(e for e in events if e.type == "note")
        decision = next(e for e in events if e.type == "decision")
        assert runner.invoke(app, ["edit", note.id, "--summary", "the queue stays local"]).exit_code == 0
        assert runner.invoke(app, ["forget", decision.id, "--yes"]).exit_code == 0

    assert refused == []
    assert left_running(run) == []
    assert unexpected(
        run.seen.written,
        trees=[machine.repo / ".hivemind", machine.home / ".hivemind", edit_hook_cache(machine.temp)],
    ) == []


def test_mcp_tools_stay_on_this_computer_and_in_their_project(machine, monkeypatch):
    import hivemind.mcp_server as server

    initialize(machine.repo)
    append_event(Event(type="issue", issue_id="0001", summary="login fails", location="src/app.py"), machine.repo)
    tools = asyncio.run(server.mcp.list_tools())
    monkeypatch.setattr(server, "_PINNED", True)
    monkeypatch.setattr(server, "_PROJECT_ROOT", machine.repo.resolve())

    with no_network() as refused, programs() as run:
        replies = {tool.name: getattr(server, tool.name)(**tool_arguments(tool)) for tool in tools}

    assert {name: reply for name, reply in replies.items() if reply.startswith("HiveMind tool error")} == {}
    assert refused == []
    assert left_running(run) == []
    # start_session brings the project's own setup up to date (self_refresh).
    trees, files = project_setup(machine.repo)
    assert unexpected(
        run.seen.written, trees=[machine.repo / ".hivemind", machine.home / ".hivemind", *trees], exact=files,
    ) == []


def test_the_edit_hook_starts_nothing_and_writes_only_its_temp_folder(machine):
    initialize(machine.repo)
    append_event(
        Event(type="attempt", issue_id="0001", outcome="failed", summary="tried a lock", location="src/app.py"),
        machine.repo,
    )
    edit = {
        "session_id": "s1", "cwd": str(machine.repo), "tool_name": "Edit",
        "tool_input": {"file_path": str(machine.repo / "src" / "app.py")},
    }

    sessions = machine.home / ".hivemind" / "sessions"

    # The first session in a project set up by an older HiveMind brings the
    # project's setup up to date: git is asked once whether the new setting
    # is tracked or ignored, and nothing outside the project is written.
    with no_network() as refused, programs() as run:
        hook_run({"hook_event_name": "SessionStart", "session_id": "s0", "source": "startup", "cwd": str(machine.repo)})
    assert refused == [] and left_running(run) == []
    assert run.started and all(Path(proc.args[0]).stem.lower() == "git" for proc, _ in run.started)
    trees, files = project_setup(machine.repo)
    assert unexpected(run.seen.written, trees=[edit_hook_cache(machine.temp), sessions, *trees], exact=files) == []

    with no_network() as refused, programs() as run:
        hook_run({"hook_event_name": "SessionStart", "session_id": "s1", "source": "startup", "cwd": str(machine.repo)})
        lessons = hook_run(edit)

    assert "tried a lock" in lessons
    assert refused == []
    assert run.attempts == 0 and left_running(run) == []
    # Besides its cache, the hook keeps each conversation's state (which
    # project, which files changed) in ~/.hivemind/sessions.
    assert unexpected(run.seen.written, trees=[edit_hook_cache(machine.temp), sessions]) == []


# ── the dashboard ────────────────────────────────────────────────────────


def test_the_dashboard_listens_on_this_computer_only_and_leaves_nothing_behind(machine):
    initialize(machine.repo)
    append_event(Event(type="issue", issue_id="0001", summary="login fails", location="src/app.py"), machine.repo)

    with no_network() as refused, programs() as run:
        server = dashboard_command.make_server(0)
        host, port = server.server_address[:2]
        serving = threading.Thread(target=server.serve_forever, daemon=True)
        serving.start()
        try:
            pages = {path: get(port, path) for path in ("/", "/p/client-repo")}
        finally:
            server.shutdown()
            server.server_close()
            serving.join(10)

    assert host == "127.0.0.1"
    assert [status for status, _ in pages.values()] == [200, 200]
    assert "login fails" in pages["/p/client-repo"][1]
    assert refused == []
    assert left_running(run, threads=False) == []
    assert run.seen.browsers == []
    assert unexpected(run.seen.written, trees=[machine.temp]) == []
    assert list(machine.temp.iterdir()) == []  # the full view's temp folder is gone
    assert fetched_from_the_web(pages["/"][1]) == []


def test_a_change_on_the_dashboard_writes_only_in_that_projects_memory(machine):
    """Editing, adding and removing from a project's page, its review, and its
    Git tab, which runs `git log` and leaves nothing running."""
    import json

    from hivemind.dashboard.server import TOKEN_HEADER

    initialize(machine.repo)
    append_event(Event(type="decision", summary="keep the queue local", id="evt_aaaaaaaaaaaaaaaaaaaa"), machine.repo)
    append_event(Event(type="note", summary="a stray note", id="evt_bbbbbbbbbbbbbbbbbbbb"), machine.repo)

    with no_network() as refused, programs() as run:
        server = dashboard_command.make_server(0)
        port = server.server_address[1]
        serving = threading.Thread(target=server.serve_forever, daemon=True)
        serving.start()
        answers = []
        try:
            for action, body in (
                ("add", {"type": "decision", "text": "retry twice"}),
                ("edit", {"id": "evt_aaaaaaaaaaaaaaaaaaaa", "text": "keep the queue on this machine"}),
                ("forget", {"ids": ["evt_bbbbbbbbbbbbbbbbbbbb"]}),
                ("review", {}),
                ("git", {}),
            ):
                connection = http.client.HTTPConnection("127.0.0.1", port, timeout=60)
                try:
                    connection.request("POST", f"/api/p/client-repo/{action}", body=json.dumps(body), headers={
                        "Content-Type": "application/json", "Origin": f"http://127.0.0.1:{port}",
                        TOKEN_HEADER: server.token})
                    answers.append(connection.getresponse().status)
                finally:
                    connection.close()
        finally:
            server.shutdown()
            server.server_close()
            serving.join(10)

    assert answers == [200, 200, 200, 200, 200]
    assert [e.summary for e in read_events(machine.repo)] == ["keep the queue on this machine", "retry twice"]
    assert refused == []
    assert left_running(run, threads=False) == []
    assert run.seen.browsers == []
    assert unexpected(run.seen.written, trees=[machine.repo / ".hivemind", edit_hook_cache(machine.temp)]) == []


def test_the_project_page_loads_nothing_from_the_web(machine):
    from hivemind.dashboard import data, pages

    initialize(machine.repo)
    append_event(Event(type="note", summary="docs at https://example.com/guide"), machine.repo)
    payload = data.project_payload("client-repo")
    assert payload is not None

    assert fetched_from_the_web(pages.project_page(payload, pages.new_nonce())) == []
    for name in ("index.html", "project.html", "message.html", "dashboard.css", "common.js", "index.js",
                 "project.js", "logo.svg", "favicon.svg"):
        text = pages.asset(name)
        assert fetched_from_the_web(text) == [], name
        assert not re.search(r"d3js\.org|cdn\.jsdelivr|unpkg\.com|fonts\.(?:googleapis|gstatic)", text), name


# ── the code itself ──────────────────────────────────────────────────────


def test_hivemind_imports_no_network_client():
    package = Path(hivemind.__file__).parent
    found = []
    for path in sorted(package.rglob("*.py")):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"), filename=str(path))):
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                names = [node.module, *(f"{node.module}.{alias.name}" for alias in node.names)]
            else:
                continue
            found += [
                f"{path.relative_to(package).as_posix()}: {name}" for name in names
                if any(name == bad or name.startswith(bad + ".") for bad in NETWORK_CLIENTS)
            ]
    assert found == []
