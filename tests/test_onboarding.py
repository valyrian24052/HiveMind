"""Automatic setup: `hm setup`, `hm check`, the assistant choice and the checklist.

Every test that switches client setup on does it inside a fake computer
(the `machine` fixture): its own home folder, and `claude` and `codex`
commands that only record what they were asked and edit the fake files the
way the real ones would. Nothing here runs a real assistant's command.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
import typer
from typer.testing import CliRunner

from conftest import set_fake_home
from hivemind import assistants, checklist, codex_config, cold_start, legacy
from hivemind.cli import app
from hivemind.commands import agent_hooks, agent_setup
from hivemind.commands import setup as hm_setup
from hivemind.storage import read_events

runner = CliRunner()
PY = sys.executable
OURS = {"command": PY, "args": ["-m", "hivemind.mcp_server"]}
USER_ADD = ["mcp", "add", "--scope", "user", "hivemind", "--", PY, "-m", "hivemind.mcp_server"]


def _key(path) -> str:
    return os.path.normcase(os.path.abspath(str(path)))


class FakeMachine:
    """`claude` and `codex` that edit the fake home's files like the real ones."""

    def __init__(self, home: Path):
        self.home = home
        self.calls: list[tuple[list[str], Path | None]] = []
        self.has_claude = True
        self.has_codex = False
        self.codex_servers: dict[str, dict] = {}
        self.failing: set[str] = set()
        self.module_gone = True  # what the older-module check answers
        # Claude Code keys a folder by the path it was started in, spelled as
        # given ("c:/x" or "C:/x"). True: a claude that always uses the
        # canonical spelling, so it cannot reach an entry saved under another.
        self.canonical_cwd = False

    # files
    @property
    def claude_json(self) -> Path:
        return self.home / ".claude.json"

    def read_claude(self) -> dict:
        return json.loads(self.claude_json.read_text(encoding="utf-8")) if self.claude_json.exists() else {}

    def write_claude(self, data: dict) -> None:
        self.claude_json.write_text(json.dumps(data), encoding="utf-8")

    def user_entry(self, entry: dict, name: str = "hivemind") -> None:
        data = self.read_claude()
        data.setdefault("mcpServers", {})[name] = {"type": "stdio", **entry}
        self.write_claude(data)

    def local_entry(self, folder: Path, name: str, entry: dict, key: str | None = None) -> None:
        data = self.read_claude()
        project = data.setdefault("projects", {}).setdefault(key or folder.as_posix(), {})
        project.setdefault("mcpServers", {})[name] = {"type": "stdio", **entry}
        self.write_claude(data)

    def local_servers(self, folder: Path) -> dict:
        """Every local entry of `folder`, whatever the spelling of its key."""
        found = {}
        for key, value in self.read_claude().get("projects", {}).items():
            if _key(key) == _key(folder):
                found.update(value.get("mcpServers", {}))
        return found

    def project_key(self, data: dict, cwd) -> str:
        """The key a `claude` started in `cwd` reads and writes."""
        spelled = Path(cwd).resolve().as_posix() if self.canonical_cwd else Path(cwd).as_posix()
        if spelled in data.get("projects", {}):
            return spelled
        return next((k for k in data.get("projects", {}) if k == spelled), spelled)

    # the commands
    def run(self, argv: list[str], cwd: Path | None = None) -> subprocess.CompletedProcess:
        program, args = Path(argv[0]).stem, list(argv[1:])
        self.calls.append((args, cwd))
        if " ".join(args[:2]) in self.failing:
            return subprocess.CompletedProcess(argv, 1, "", "it went wrong")
        if program == "claude":
            return self._claude(argv, args, cwd)
        return self._codex(argv, args)

    def _claude(self, argv, args, cwd):
        data = self.read_claude()
        if args[:2] == ["mcp", "add"]:
            sep = args.index("--")
            scope = args[args.index("--scope") + 1]
            entry = {"type": "stdio", "command": args[sep + 1], "args": args[sep + 2:], "env": {}}
            if scope == "user":
                data.setdefault("mcpServers", {})[args[sep - 1]] = entry
            else:
                project = data.setdefault("projects", {}).setdefault(self.project_key(data, cwd), {})
                project.setdefault("mcpServers", {})[args[sep - 1]] = entry
        elif args[:2] == ["mcp", "remove"]:
            rest, scope, names = args[2:], "local", []
            while rest:
                if rest[0] in ("-s", "--scope"):
                    scope, rest = rest[1], rest[2:]
                else:
                    names, rest = names + [rest[0]], rest[1:]
            name = names[0]
            if scope == "user":
                servers = data.get("mcpServers", {})
            else:
                servers = data.get("projects", {}).get(self.project_key(data, cwd), {}).get("mcpServers", {})
            if name not in servers:
                return subprocess.CompletedProcess(argv, 1, "", f"No {scope}-scoped MCP server found")
            del servers[name]
        self.write_claude(data)
        return subprocess.CompletedProcess(argv, 0, "", "")

    def _codex(self, argv, args):
        if args[:2] == ["mcp", "list"]:
            rows = [{"name": n, "transport": {"type": "stdio", **e}} for n, e in self.codex_servers.items()]
            return subprocess.CompletedProcess(argv, 0, json.dumps(rows), "")
        if args[:2] == ["mcp", "add"]:
            sep = args.index("--")
            self.codex_servers[args[2]] = {"command": args[sep + 1], "args": args[sep + 2:]}
        elif args[:2] == ["mcp", "remove"]:
            self.codex_servers.pop(args[2], None)
        return subprocess.CompletedProcess(argv, 0, "", "")

    def cli_calls(self) -> list[list[str]]:
        return [args for args, _ in self.calls]


@pytest.fixture
def machine_home(tmp_path, monkeypatch) -> FakeMachine:
    home = tmp_path / "home"
    home.mkdir()
    set_fake_home(monkeypatch, home)
    monkeypatch.delenv("CODEX_HOME", raising=False)
    return FakeMachine(home)


@pytest.fixture
def machine(machine_home, monkeypatch) -> FakeMachine:
    """Client setup switched on, against the fake computer only."""
    fake = machine_home
    monkeypatch.delenv(assistants.GUARD, raising=False)
    monkeypatch.setattr(assistants, "find_claude", lambda: str(fake.home / "bin" / "claude") if fake.has_claude else None)
    monkeypatch.setattr(assistants, "find_codex", lambda: str(fake.home / "bin" / "codex") if fake.has_codex else None)
    monkeypatch.setattr(hm_setup, "_run", fake.run)
    monkeypatch.setattr(hm_setup, "older_module_gone", lambda entry: fake.module_gone)
    monkeypatch.setattr(agent_setup, "ephemeral_install", lambda: False)
    hook = fake.home / "bin" / "hm-edit-hook.exe"
    hook.parent.mkdir()
    hook.write_text("", encoding="utf-8")
    monkeypatch.setattr(agent_hooks, "resolve_hook_binary", lambda: str(hook))
    return fake


@pytest.fixture
def repo(tmp_path) -> Path:
    project = tmp_path / "client-a"
    (project / "src").mkdir(parents=True)
    (project / "README.md").write_text(
        "# Client A\n\nWeekly demand forecasts for the oncology brands, built from the claims feed.\n",
        encoding="utf-8",
    )
    return project


def invoke(args: list[str], cwd: Path, monkeypatch, input: str | None = None):
    monkeypatch.chdir(cwd)
    return runner.invoke(app, args, input=input)


# ── the remembered answer ───────────────────────────────────────────────


def test_the_answer_is_remembered_for_the_whole_computer():
    assert assistants.remembered() is None
    path = assistants.remember(["codex"])
    assert assistants.remembered() == ["codex"]
    assert path.name == "settings.toml"
    # A config.toml there would make ~/.hivemind look like a project's memory.
    assert not (path.parent / "config.toml").exists()


def test_remember_and_forget_keep_other_settings():
    path = assistants.settings_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("# mine\ntheme = \"dark\"\n", encoding="utf-8")
    assistants.remember(["claude-code", "codex"])
    assert assistants.remembered() == ["claude-code", "codex"]
    assert "theme = \"dark\"" in path.read_text(encoding="utf-8")
    assert assistants.forget()
    assert assistants.remembered() is None
    assert path.read_text(encoding="utf-8").startswith("# mine\ntheme = \"dark\"\n")


def test_a_settings_file_that_cannot_be_written_only_costs_the_answer(tmp_path, monkeypatch, capsys):
    blocker = tmp_path / "not-a-folder"
    blocker.write_text("x", encoding="utf-8")
    monkeypatch.setattr(assistants, "settings_path", lambda: blocker / "settings.toml")
    assistants.remember(["codex"])  # no traceback
    assert "Could not save" in capsys.readouterr().err
    assert assistants.remembered() is None and assistants.forget() is False


@pytest.mark.parametrize("values, expected", [
    (["Claude"], (["claude-code"], [])),
    (["codex", "claude-code"], (["claude-code", "codex"], [])),
    (["both"], (["claude-code", "codex"], [])),
    (["claude-code,codex"], (["claude-code", "codex"], [])),
    (["cursor"], (None, ["cursor"])),
    ([], (None, [])),
])
def test_agent_names(values, expected):
    assert assistants.parse(values) == expected


def test_an_unknown_assistant_stops_before_anything_is_written(repo, monkeypatch):
    with pytest.raises(typer.Exit):
        assistants.parse(["vscode"])
    result = invoke(["init", "--agent", "vscode"], repo, monkeypatch)
    assert result.exit_code == 1
    assert not (repo / ".hivemind").exists()


def test_without_an_answer_the_installed_assistants_are_used(machine):
    machine.has_claude, machine.has_codex = False, True
    assert assistants.default_choice() == ["codex"]
    machine.has_codex = False
    assert assistants.default_choice() == ["claude-code"]  # none found: the usual one


def test_the_agent_flag_answers_and_updates_the_answer(machine, repo, monkeypatch):
    assistants.remember(["claude-code"])
    result = invoke(["setup", "--agent", "both"], repo, monkeypatch)
    assert result.exit_code == 0, result.output
    assert assistants.remembered() == ["claude-code", "codex"]


def test_a_detected_answer_is_used_but_not_remembered(machine, repo, monkeypatch):
    result = invoke(["setup"], repo, monkeypatch)
    assert result.exit_code == 0, result.output
    assert USER_ADD in machine.cli_calls()
    assert assistants.remembered() is None  # installing Codex later is picked up


def test_the_question_is_asked_once_then_remembered(machine, repo, monkeypatch):
    monkeypatch.setattr(cold_start, "interactive", lambda: True)
    first = invoke(["setup"], repo, monkeypatch, input="2\n")
    assert first.exit_code == 0, first.output
    assert "Which AI assistant do you use?" in first.output
    assert "1  Claude Code  (found on this computer)" in first.output
    assert assistants.remembered() == ["codex"]
    second = invoke(["setup"], repo, monkeypatch)
    assert "Which AI assistant" not in second.output


def test_non_interactive_init_uses_the_remembered_answer(repo, monkeypatch):
    assistants.remember(["codex"])
    result = invoke(["init", "--no-hooks"], repo, monkeypatch)
    assert result.exit_code == 0, result.output
    assert "Which AI assistant" not in result.output
    assert cold_start.read_setup(repo)["assistants"] == ["codex"]


def test_init_in_a_terminal_shows_the_plan_asks_then_confirms_once(machine, repo, monkeypatch):
    monkeypatch.setattr(cold_start, "interactive", lambda: True)
    result = invoke(["init", "--no-hooks"], repo, monkeypatch, input="3\ny\n")
    assert result.exit_code == 0, result.output
    out = result.output
    assert out.index("HiveMind setup for") < out.index("Which AI assistant") < out.index("Set it up?")
    assert out.count("Set it up?") == 1
    assert "you choose next (Claude Code found on this computer)" in out
    assert assistants.remembered() == ["claude-code", "codex"]
    assert cold_start.read_setup(repo)["assistants"] == ["claude-code", "codex"]


def test_a_remembered_answer_is_not_asked_again(machine, repo, monkeypatch):
    assistants.remember(["claude-code"])
    monkeypatch.setattr(cold_start, "interactive", lambda: True)
    result = invoke(["init", "--no-hooks"], repo, monkeypatch, input="y\n")
    assert result.exit_code == 0, result.output
    assert "Which AI assistant" not in result.output
    assert "Claude Code" in result.output and "connect once, for all projects" in result.output


def test_yes_asks_nothing(machine, repo, monkeypatch):
    monkeypatch.setattr(cold_start, "interactive", lambda: True)
    result = invoke(["init", "--no-hooks", "--yes"], repo, monkeypatch)
    assert result.exit_code == 0, result.output
    assert "Which AI assistant" not in result.output and "Set it up?" not in result.output


def test_declining_writes_nothing_and_remembers_nothing(machine, repo, monkeypatch):
    monkeypatch.setattr(cold_start, "interactive", lambda: True)
    result = invoke(["init", "--no-hooks"], repo, monkeypatch, input="2\nn\n")
    assert result.exit_code == 1
    assert not (repo / ".hivemind").exists()
    assert assistants.remembered() is None
    assert machine.calls == []


# ── Claude Code, once for all projects ──────────────────────────────────


def test_claude_code_is_connected_once_for_all_projects(machine):
    step = machine_setup_step(["claude-code"], "Claude Code")
    assert step.status == hm_setup.CHANGED
    assert machine.calls[0] == (USER_ADD, None)
    entry = machine.read_claude()["mcpServers"]["hivemind"]
    assert entry["command"] == PY and entry["args"] == ["-m", "hivemind.mcp_server"]


def machine_setup_step(keys, label):
    steps = hm_setup.machine_setup(keys)
    return next(step for step in steps if step.label == label)


def test_a_second_run_changes_nothing(machine):
    hm_setup.machine_setup(["claude-code", "codex"])
    machine.calls.clear()
    steps = hm_setup.machine_setup(["claude-code", "codex"])
    assert machine.cli_calls() == []
    assert {step.status for step in steps} == {hm_setup.OK}
    assert [step.message for step in steps if step.label == "Hooks"] == ["already installed"]


@pytest.mark.parametrize("stale", [
    {"command": "C:/old/venv/Scripts/python.exe", "args": ["-m", "hivemind.mcp_server"]},
    {"command": PY, "args": ["-m", legacy.LEGACY_SERVER_MODULE]},
    {"command": "C:/old/venv/Scripts/hm-mcp.exe", "args": []},
])
def test_a_stale_entry_is_replaced(machine, stale):
    machine.user_entry(stale)
    step = hm_setup.connect_claude()
    assert step.status == hm_setup.CHANGED and "updated" in step.message
    assert machine.cli_calls() == [["mcp", "remove", "hivemind", "-s", "user"], USER_ADD]


def test_a_pinned_entry_and_one_under_another_name_are_left_alone(machine):
    machine.user_entry({"command": PY, "args": ["-m", "hivemind.mcp_server", "--root", "C:/one/repo"]})
    assert "pinned to one project" in hm_setup.connect_claude().message
    machine.write_claude({"mcpServers": {"hm": {"command": "C:/x/hm-mcp.exe", "args": []}}})
    assert hm_setup.connect_claude().message == "already connected, as 'hm'"
    assert machine.calls == []


def test_another_programs_hivemind_server_is_left_alone(machine):
    machine.user_entry({"command": "npx", "args": ["some-other-hivemind"]})
    step = hm_setup.connect_claude()
    assert step.status == hm_setup.FAILED and "another program" in step.message
    assert machine.calls == []


def test_claude_code_not_installed_is_reported(machine):
    machine.has_claude = False
    step = hm_setup.connect_claude()
    assert step.status == hm_setup.FAILED and "not found on this computer" in step.message


def test_a_failing_claude_command_is_reported(machine):
    machine.failing.add("mcp add")
    step = hm_setup.connect_claude()
    assert step.status == hm_setup.FAILED and "it went wrong" in step.message


# ── the per-folder entries older versions added ─────────────────────────


def test_old_per_folder_entries_are_removed_and_other_servers_kept(machine, tmp_path):
    folders = {name: tmp_path / name for name in "abdefg"}
    for folder in folders.values():
        folder.mkdir()
    older = {"command": PY, "args": ["-m", legacy.LEGACY_SERVER_MODULE]}
    machine.local_entry(folders["a"], "hivemind", {"command": "C:/old/python.exe", "args": ["-m", "hivemind.mcp_server"]})
    machine.local_entry(folders["b"], legacy.LEGACY_SERVER_NAME, older)
    machine.local_entry(tmp_path / "gone", "hivemind", OURS)  # the folder no longer exists
    machine.local_entry(folders["d"], legacy.LEGACY_SERVER_NAME, {"command": "C:/tools/pjm-mcp.exe", "args": []})
    machine.local_entry(folders["e"], "hivemind", {**OURS, "args": [*OURS["args"], "--root", str(folders["e"])]})
    machine.local_entry(folders["f"], "memory", OURS)  # HiveMind, but not under its name
    machine.local_entry(folders["g"], legacy.LEGACY_SERVER_NAME, {"command": "npx", "args": ["other"]})

    steps = hm_setup.machine_setup(["claude-code"])

    removals = [(args, cwd) for args, cwd in machine.calls if args[:2] == ["mcp", "remove"]]
    assert removals == [
        (["mcp", "remove", "hivemind", "-s", "local"], folders["a"]),
        (["mcp", "remove", legacy.LEGACY_SERVER_NAME, "-s", "local"], folders["b"]),
    ]
    assert "removed the old per-folder entry in 2 folders" in [s.message for s in steps]
    assert machine.local_servers(folders["a"]) == {} and machine.local_servers(folders["b"]) == {}
    for kept in "defg":
        assert machine.local_servers(folders[kept]), kept


def test_an_older_module_entry_whose_python_still_has_it_is_kept(machine, tmp_path):
    machine.module_gone = False  # a working older server, e.g. the upstream install
    machine.local_entry(tmp_path, legacy.LEGACY_SERVER_NAME, {"command": PY, "args": ["-m", legacy.LEGACY_SERVER_MODULE]})
    hm_setup.machine_setup(["claude-code"])
    assert not any(args[:2] == ["mcp", "remove"] for args, _ in machine.calls)


# ~/.claude.json can list one folder twice, as "c:/x" and "C:/x": Claude Code
# keys a folder by the path it was started in, and launchers differ in how
# they spell the drive letter.
windows_only = pytest.mark.skipif(sys.platform != "win32", reason="drive letters are a Windows thing")
STALE = {"command": "C:/old/python.exe", "args": ["-m", "hivemind.mcp_server"]}


def _other_spelling(folder: Path) -> str:
    text = folder.as_posix()
    return text[0].swapcase() + text[1:]


def test_folders_are_listed_briefly():
    folders = [Path(name) for name in "abcde"]
    assert hm_setup.folder_list(folders[:1]) == "a"
    assert hm_setup.folder_list(folders[:2]) == "a and b"
    assert hm_setup.folder_list(folders[:3]) == "a, b and c"
    assert hm_setup.folder_list(folders) == "a, b, c and 2 more"


@windows_only
def test_same_path_ignores_case_on_windows():
    assert cold_start.same_path(Path("c:/Some/Folder"), Path("C:/some/FOLDER"))


@windows_only
def test_every_spelling_of_a_folder_is_looked_at(machine, tmp_path):
    folder = tmp_path / "proj"
    folder.mkdir()
    machine.local_entry(folder, "other", {"command": "npx", "args": []})  # first key: no hivemind
    machine.local_entry(folder, "hivemind", OURS, key=_other_spelling(folder))
    assert cold_start.local_server(folder) == {"type": "stdio", **OURS}
    assert [key for key, _ in cold_start.local_servers(folder)] == [_other_spelling(folder)]
    assert hm_setup.leftover_folders() == [Path(_other_spelling(folder))]


@windows_only
def test_both_spellings_lose_their_old_entry(machine, tmp_path):
    folder = tmp_path / "proj"
    folder.mkdir()
    machine.local_entry(folder, "hivemind", STALE)
    machine.local_entry(folder, legacy.LEGACY_SERVER_NAME, {"command": PY, "args": ["-m", legacy.LEGACY_SERVER_MODULE]},
                        key=_other_spelling(folder))
    steps = hm_setup.machine_setup(["claude-code"])
    assert "removed the old per-folder entry in 1 folder" in [s.message for s in steps]
    assert machine.local_servers(folder) == {}
    removals = [str(cwd) for args, cwd in machine.calls if args[:2] == ["mcp", "remove"]]
    assert removals == [str(folder), str(Path(_other_spelling(folder)))]  # each from its own spelling


@windows_only
def test_an_entry_left_under_another_spelling_is_named_not_reported_clean(machine, repo, monkeypatch):
    machine.canonical_cwd = True  # this claude cannot reach the "c:/..." key
    assert invoke(["init", "--no-hooks"], repo, monkeypatch).exit_code == 0
    machine.local_entry(repo, "hivemind", STALE, key=_other_spelling(repo))
    result = invoke(["setup"], repo, monkeypatch)
    assert result.exit_code == 1
    assert f"could not remove the old per-folder entry in {Path(_other_spelling(repo))}" in result.output
    check = invoke(["check"], repo, monkeypatch)
    assert check.exit_code == 1
    assert f"an old per-folder entry is still in {Path(_other_spelling(repo))}" in check.output


@windows_only
def test_undo_takes_the_entry_out_of_every_spelling(machine, repo, monkeypatch):
    assert invoke(["init", "--no-hooks", "--no-mcp-config"], repo, monkeypatch).exit_code == 0
    machine.local_entry(repo, "hivemind", OURS)
    machine.local_entry(repo, "hivemind", OURS, key=_other_spelling(repo))
    monkeypatch.setattr(cold_start, "find_claude", lambda: "claude")
    monkeypatch.setattr(cold_start, "_claude", lambda claude, root, *args: machine.run([claude, "mcp", *args], root))
    result = invoke(["init", "--undo", "--yes"], repo, monkeypatch)
    assert result.exit_code == 0, result.output
    assert "Claude Code: disconnected from this folder." in result.output
    assert machine.local_servers(repo) == {}


@windows_only
def test_undo_names_an_entry_it_could_not_reach(machine, repo, monkeypatch):
    machine.canonical_cwd = True
    assert invoke(["init", "--no-hooks", "--no-mcp-config"], repo, monkeypatch).exit_code == 0
    machine.local_entry(repo, "hivemind", OURS, key=_other_spelling(repo))
    monkeypatch.setattr(cold_start, "find_claude", lambda: "claude")
    monkeypatch.setattr(cold_start, "_claude", lambda claude, root, *args: machine.run([claude, "mcp", *args], root))
    result = invoke(["init", "--undo", "--yes"], repo, monkeypatch)
    assert f"could not remove the entry saved for {_other_spelling(repo)}" in result.output


def test_old_entries_stay_when_connecting_failed(machine, tmp_path):
    machine.failing.add("mcp add")
    machine.local_entry(tmp_path, "hivemind", OURS)
    hm_setup.machine_setup(["claude-code"])
    assert machine.local_servers(tmp_path)  # the folder keeps working


def test_the_older_module_check_runs_the_entrys_python(tmp_path):
    # This test environment has no older package, so its Python cannot run the entry.
    assert hm_setup.older_module_gone({"command": PY, "args": ["-m", legacy.LEGACY_SERVER_MODULE]})
    assert hm_setup.older_module_gone({"command": str(tmp_path / "moved" / "python.exe")})
    assert not hm_setup.older_module_gone({"command": "no-such-python-here"})  # cannot tell


# ── Codex ───────────────────────────────────────────────────────────────


CODEX_BEFORE = (
    '# my settings\r\nmodel = "gpt-5"  # keep\r\n\r\n'
    '[mcp_servers.github]\r\ncommand = "npx"\r\nargs = ["gh"]\r\n'
)


def test_codex_without_its_command_gets_a_table_and_the_rest_is_kept(machine):
    config = machine.home / ".codex" / "config.toml"
    config.parent.mkdir()
    config.write_bytes(CODEX_BEFORE.encode("utf-8"))

    step = machine_setup_step(["codex"], "Codex")

    assert step.status == hm_setup.CHANGED
    raw = config.read_bytes().decode("utf-8")
    assert raw.startswith(CODEX_BEFORE)
    assert "\n" not in raw.replace("\r\n", "")  # its own line endings kept
    servers = codex_config.servers(config)
    assert servers["hivemind"] == OURS and servers["github"] == {"command": "npx", "args": ["gh"]}
    assert config.with_name("config.toml.hm-bak").read_bytes() == CODEX_BEFORE.encode("utf-8")
    assert not config.with_name("config.toml.hm-tmp").exists()
    assert machine.calls == []  # no codex command was run


def test_a_stale_codex_table_is_updated_and_its_other_keys_kept(machine):
    config = machine.home / ".codex" / "config.toml"
    config.parent.mkdir()
    config.write_text(
        '[mcp_servers.hivemind]\ncommand = "C:\\\\old\\\\python.exe"\nargs = [\n  "-m",\n  "hivemind.mcp_server",\n]\n'
        'startup_timeout_sec = 30\n\n[mcp_servers.hivemind.env]\nKEEP = "1"\n\n[other]\nx = 1\n',
        encoding="utf-8",
    )
    step = hm_setup.connect_codex()
    assert step.status == hm_setup.CHANGED and "updated" in step.message
    entry = codex_config.servers(config)["hivemind"]
    assert entry["command"] == PY and entry["args"] == OURS["args"]
    assert entry["startup_timeout_sec"] == 30 and entry["env"] == {"KEEP": "1"}
    assert "[other]\nx = 1" in config.read_text(encoding="utf-8")
    assert hm_setup.connect_codex().message == "already connected for all projects"


def test_an_unreadable_codex_config_is_left_untouched(machine):
    config = machine.home / ".codex" / "config.toml"
    config.parent.mkdir()
    config.write_text("this is = = not toml\n", encoding="utf-8")
    step = hm_setup.connect_codex()
    assert step.status == hm_setup.FAILED and "not valid TOML" in step.message
    assert config.read_text(encoding="utf-8") == "this is = = not toml\n"


def test_a_codex_config_that_is_not_text_is_left_untouched(machine):
    config = machine.home / ".codex" / "config.toml"
    config.parent.mkdir()
    config.write_bytes(b'model = "\xff\xfe"\n')
    step = hm_setup.connect_codex()
    assert step.status == hm_setup.FAILED and "could not be read" in step.message
    assert config.read_bytes() == b'model = "\xff\xfe"\n'
    item = next(i for i in checklist.machine_items(["codex"]) if i.label == "Codex")
    assert item.state == checklist.BROKEN and "could not read" in item.detail


def test_a_pinned_codex_entry_is_left_alone(machine):
    config = machine.home / ".codex" / "config.toml"
    config.parent.mkdir()
    pinned = f'[mcp_servers.hivemind]\ncommand = {json.dumps(PY)}\nargs = ["-m", "hivemind.mcp_server", "--root", "C:/r"]\n'
    config.write_text(pinned, encoding="utf-8")
    assert "pinned" in hm_setup.connect_codex().message
    assert config.read_text(encoding="utf-8") == pinned


def test_codex_with_its_command_is_set_up_through_it(machine):
    machine.has_codex = True
    machine.codex_servers["github"] = {"command": "npx", "args": ["gh"]}
    step = hm_setup.connect_codex()
    assert step.status == hm_setup.CHANGED
    assert machine.cli_calls() == [["mcp", "list", "--json"], ["mcp", "add", "hivemind", "--", PY, "-m", "hivemind.mcp_server"]]
    assert machine.codex_servers["hivemind"] == OURS
    machine.calls.clear()
    assert hm_setup.connect_codex().status == hm_setup.OK
    assert machine.cli_calls() == [["mcp", "list", "--json"]]


def test_a_stale_codex_entry_is_replaced_through_its_command(machine):
    machine.has_codex = True
    machine.codex_servers["hivemind"] = {"command": "C:/old/python.exe", "args": ["-m", "hivemind.mcp_server"]}
    step = hm_setup.connect_codex()
    assert step.status == hm_setup.CHANGED and "updated" in step.message
    assert machine.cli_calls()[1:] == [["mcp", "remove", "hivemind"], ["mcp", "add", "hivemind", "--", PY, "-m", "hivemind.mcp_server"]]
    assert machine.codex_servers["hivemind"] == OURS


def test_an_older_codex_without_a_json_list_is_read_from_its_file(machine):
    machine.has_codex = True
    machine.failing = {"mcp list"}
    config = machine.home / ".codex" / "config.toml"
    config.parent.mkdir()
    config.write_text(f'[mcp_servers.hivemind]\ncommand = {json.dumps(PY)}\nargs = ["-m", "hivemind.mcp_server"]\n', encoding="utf-8")
    step = hm_setup.connect_codex()
    assert step.status == hm_setup.OK, step.message
    assert machine.cli_calls() == [["mcp", "list", "--json"]]


def test_codex_tables_with_quoted_names_are_recognised(tmp_path):
    config = tmp_path / "config.toml"
    config.write_text('[mcp_servers."hivemind"]\ncommand = "old"\nargs = []\n', encoding="utf-8")
    assert codex_config.upsert("hivemind", OURS, config) == "updated"
    assert codex_config.servers(config)["hivemind"] == OURS
    assert codex_config.remove("hivemind", config)
    assert codex_config.servers(config) == {}


# ── hooks ───────────────────────────────────────────────────────────────


def test_hooks_are_installed_for_each_chosen_assistant(machine):
    step = machine_setup_step(["claude-code", "codex"], "Hooks")
    assert step.message == "installed for Claude Code and Codex"
    assert hm_setup.hooks_missing(["claude-code", "codex"]) == []
    claude = json.loads((machine.home / ".claude" / "settings.json").read_text(encoding="utf-8"))
    assert set(agent_hooks.AGENTS["claude-code"]["events"]) <= set(claude["hooks"])
    assert (machine.home / ".codex" / "hooks.json").is_file()


def test_hooks_pointing_at_a_moved_install_count_as_missing(machine, tmp_path):
    agent_hooks.install("claude-code", binary=str(tmp_path / "moved" / "hm-edit-hook.exe"))
    assert hm_setup.hooks_missing(["claude-code"]) == ["claude-code"]


# ── switched off ────────────────────────────────────────────────────────


def test_nothing_touches_an_assistant_when_client_setup_is_off(machine_home, repo, monkeypatch):
    calls = []
    monkeypatch.setattr(hm_setup, "_run", lambda *a, **k: calls.append(a))
    setup_result = invoke(["setup", "--agent", "both"], repo, monkeypatch)
    init_result = invoke(["init", "--no-hooks"], repo, monkeypatch)
    assert setup_result.exit_code == 0 and init_result.exit_code == 0, init_result.output
    assert f"turned off on this computer ({assistants.GUARD} is set)" in setup_result.output
    assert calls == []
    assert sorted(p.name for p in machine_home.home.iterdir()) == []  # no client file appeared
    assert "not checked" in init_result.output


# ── hm setup --remove and --print-config ────────────────────────────────


def test_remove_takes_back_the_machine_setup_and_keeps_project_memory(machine, repo, monkeypatch):
    assert invoke(["init", "--no-hooks", "--agent", "both"], repo, monkeypatch).exit_code == 0
    machine.local_entry(repo, "hivemind", OURS)
    assert machine.read_claude()["mcpServers"]["hivemind"]
    result = invoke(["setup", "--remove"], repo, monkeypatch)
    assert result.exit_code == 0, result.output
    assert "hivemind" not in machine.read_claude().get("mcpServers", {})
    assert machine.local_servers(repo) == {}
    assert "hivemind" not in codex_config.servers()
    assert hm_setup.hooks_missing(["claude-code", "codex"]) == ["claude-code", "codex"]
    assert assistants.remembered() is None
    assert (repo / ".hivemind" / "events.jsonl").is_file()
    again = invoke(["setup", "--remove"], repo, monkeypatch)
    assert again.exit_code == 0 and "nothing to remove" in again.output


def test_remove_asks_nothing_even_in_a_terminal(machine, repo, monkeypatch):
    # The uninstaller runs `hm setup --remove` halfway through its own work.
    assert invoke(["setup", "--agent", "claude-code"], repo, monkeypatch).exit_code == 0
    monkeypatch.setattr(cold_start, "interactive", lambda: True)
    result = invoke(["setup", "--remove"], repo, monkeypatch, input="")
    assert result.exit_code == 0, result.output
    assert "?" not in result.output
    assert "hivemind" not in machine.read_claude().get("mcpServers", {})


def test_print_config_prints_a_config_and_changes_nothing(machine, tmp_path, monkeypatch):
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    result = invoke(["setup", "--print-config"], elsewhere, monkeypatch)
    assert result.exit_code == 0
    assert '"mcpServers"' in result.output and "[mcp_servers.hivemind]" in result.output
    assert "This project is registered" not in result.output  # not in a project
    assert machine.calls == [] and not machine.claude_json.exists()


def test_init_prints_no_config_to_paste(repo, monkeypatch):
    result = invoke(["init", "--no-hooks"], repo, monkeypatch)
    assert result.exit_code == 0, result.output
    assert "mcpServers" not in result.output and "mcp-config-single" not in result.output


# ── hm init, end to end ─────────────────────────────────────────────────


def test_init_connects_the_assistant_and_ends_with_the_checklist(machine, repo, monkeypatch):
    result = invoke(["init", "--no-hooks"], repo, monkeypatch)
    assert result.exit_code == 0, result.output
    out = result.output
    assert USER_ADD in machine.cli_calls()
    assert "Connecting Claude Code, once for all projects:" in out
    assert "Claude Code: connected for all projects" in out
    assert "Project purpose: taken from README.md" in out
    for label, detail in (
        ("Memory", ".hivemind/ (stays on this machine)"),
        ("Project context", "purpose from README.md"),
        ("Claude Code", "connected (all projects)"),
        ("Codex", "not chosen"),
        ("Hooks", "installed"),
        ("First AI pass", "not done yet"),
    ):
        assert f"{label:<16}{detail}" in out, label
    assert "Next: open Claude Code in this folder and paste this as your first message:" in out
    assert checklist.PROMPT in out
    assert cold_start.read_setup(repo)["assistants"] == ["claude-code"]


def test_init_exits_1_when_the_assistant_could_not_be_connected(machine, repo, monkeypatch):
    machine.has_claude = False
    result = invoke(["init", "--no-hooks"], repo, monkeypatch)
    assert result.exit_code == 1
    assert (repo / ".hivemind").is_dir()  # the project part is done
    assert "Claude Code: not found on this computer" in result.output
    assert "Claude Code     not found on this computer" in result.output


def test_init_records_an_upgrade_for_the_checklist(repo, monkeypatch):
    older = repo / legacy.LEGACY_MEM_DIR
    (older / "issues").mkdir(parents=True)
    (older / "config.toml").write_text('recent_days = 30\n', encoding="utf-8")
    from hivemind.models import Event

    lines = [json.dumps(Event(type="note", summary=f"note {n}").to_dict()) for n in range(3)]
    (older / "events.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")
    result = invoke(["init", "--no-hooks"], repo, monkeypatch)
    assert result.exit_code == 0, result.output
    assert cold_start.read_setup(repo)["upgraded"]["entries"] == 3
    assert f"{'Older memory':<16}upgraded, 3 entries kept" in result.output


# ── hm check ────────────────────────────────────────────────────────────


def test_check_exits_1_until_the_first_ai_pass_is_done(machine, repo, monkeypatch):
    assert invoke(["init", "--no-hooks"], repo, monkeypatch).exit_code == 0
    pending = invoke(["check"], repo / "src", monkeypatch)  # from a subfolder too
    assert pending.exit_code == 1
    assert f"HiveMind check for {repo}" in pending.output
    assert f"{'First AI pass':<16}not done yet" in pending.output
    assert checklist.PROMPT in pending.output
    cold_start.complete_setup(repo, "Filled the purpose and structure.")
    done = invoke(["check"], repo, monkeypatch)
    assert done.exit_code == 0, done.output
    assert f"{'First AI pass':<16}done" in done.output
    assert "Everything is set up." in done.output
    assert checklist.PROMPT not in done.output


def test_check_outside_a_project_says_to_run_init(machine, tmp_path, monkeypatch):
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    result = invoke(["check"], elsewhere, monkeypatch)
    assert result.exit_code == 1
    assert "not set up here; run hm init in your project's folder" in result.output
    assert not (elsewhere / ".hivemind").exists()


def test_check_finds_a_folder_entry_hiding_the_one_for_all_projects(machine, repo, monkeypatch):
    assert invoke(["init", "--no-hooks"], repo, monkeypatch).exit_code == 0
    machine.local_entry(repo, "hivemind", OURS)
    result = invoke(["check"], repo, monkeypatch)
    assert result.exit_code == 1
    assert f"connected, but an old per-folder entry is still in {repo}; run hm setup" in result.output


def test_check_says_what_to_run_when_the_machine_is_not_set_up(machine, repo, monkeypatch):
    assert invoke(["init", "--no-hooks", "--no-mcp-config"], repo, monkeypatch).exit_code == 0
    result = invoke(["check"], repo, monkeypatch)
    assert result.exit_code == 1
    assert f"{'Claude Code':<16}not connected yet; run hm setup" in result.output
    assert f"{'Hooks':<16}not installed for Claude Code; run hm setup" in result.output


def test_check_calls_an_older_hook_install_out_of_date_not_missing(machine, repo, monkeypatch):
    assert invoke(["init", "--no-hooks", "--no-mcp-config"], repo, monkeypatch).exit_code == 0
    # What an older version registered: two events, run through a shell.
    settings = machine.home / ".claude" / "settings.json"
    settings.parent.mkdir(parents=True, exist_ok=True)
    hook = str(machine.home / "bin" / "hm-edit-hook.exe")
    old = {"type": "command", "command": hook, "timeout": 10}
    settings.write_text(json.dumps({"hooks": {
        "PreToolUse": [{"matcher": "Edit|Write|MultiEdit", "hooks": [old]}],
        "SessionStart": [{"hooks": [old]}],
    }}), encoding="utf-8")

    result = invoke(["check"], repo, monkeypatch)

    assert result.exit_code == 1
    assert f"{'Hooks':<16}out of date for Claude Code; run hm setup" in result.output
    assert "not installed" not in result.output.split("Hooks", 1)[1].splitlines()[0]
    agent_hooks.install("claude-code")
    assert f"{'Hooks':<16}installed" in invoke(["check"], repo, monkeypatch).output


def test_the_first_message_is_given_for_each_chosen_assistant():
    items = [checklist.Item(checklist.DONE, "Memory", "x"), checklist.Item(checklist.TODO, "First AI pass", "not done yet")]
    lines = checklist.next_steps(items, ["claude-code", "codex"])
    text = "\n".join(lines)
    assert "Next: open Claude Code or Codex in this folder" in text
    assert f"In Claude Code:\n    {checklist.PROMPT}" in text
    assert f"In Codex:\n    {checklist.CODEX_PROMPT}" in text
    assert "start_session" in checklist.CODEX_PROMPT


def test_the_session_checklist_matches_the_first_message():
    from hivemind.session_start import SETUP_CHECKLIST

    for words in ("README", ".hivemind/purpose.md", "purpose",
                  "add_decision", "complete_setup", "Seeded by hm init"):
        assert words in SETUP_CHECKLIST, words
    for words in ("README", "purpose", ".hivemind/purpose.md", "decisions", "finish the HiveMind setup"):
        assert words in checklist.PROMPT, words
    for gone in ("PROJECT_MAP", "## Structure", "Relationships"):
        assert gone not in SETUP_CHECKLIST and gone not in checklist.PROMPT, gone


def test_check_prints_ascii_marks_on_a_console_that_cannot_show_symbols(tmp_path):
    folder = tmp_path / "plain"
    folder.mkdir()
    env = {**os.environ, "PYTHONIOENCODING": "cp1252", "HIVEMIND_HOME": str(tmp_path / "hm")}
    result = subprocess.run(
        [sys.executable, "-m", "hivemind.cli", "check"], cwd=folder, env=env,
        capture_output=True, text=True, encoding="cp1252", timeout=120,
    )
    assert result.returncode == 1, result.stderr
    assert "Traceback" not in result.stderr
    assert "  x Memory          not set up here" in result.stdout
    assert "  - Codex" in result.stdout
