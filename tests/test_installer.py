"""The one-step installer, the wheel it installs, and `hm --version`.

scripts/install.py does the work on every platform. install.cmd (Windows)
and install.sh (macOS, Linux) only find a Python 3 to run it with. Nothing
here touches the real machine: every install gets a prefix and bin folder
in pytest's temp folders, the PATH editor is a fake, and the real registry
editor fails the test if anything reaches it.

The full install of the real package needs the network and a few minutes,
so it runs only on request:

    HM_TEST_INSTALLER=1 pytest tests/test_installer.py

The wheel-contents test builds a wheel with the build and hatchling
packages. Without them, point it at a wheel built another way:

    pip wheel --no-deps -w <folder> .
    HM_TEST_WHEEL=<folder> pytest tests/test_installer.py
"""
from __future__ import annotations

import ast
import base64
import contextlib
import hashlib
import importlib.util
import io
import json
import os
import queue
import shutil
import subprocess
import sys
import threading
import time
import zipfile
from pathlib import Path

import pytest
from typer.testing import CliRunner

import hivemind
from hivemind.cli import app

REPO = Path(__file__).resolve().parents[1]
PACKAGE = REPO / "src" / "hivemind"
SCRIPT = REPO / "scripts" / "install.py"
CMD = REPO / "scripts" / "install.cmd"
SH = REPO / "scripts" / "install.sh"
DONE = "Done. Next: open a project folder and run hm init"
WINDOWS = os.name == "nt"
EXE = ".exe" if WINDOWS else ""

windows_only = pytest.mark.skipif(not WINDOWS, reason="Windows only")
full_install = pytest.mark.skipif(
    os.environ.get("HM_TEST_INSTALLER") != "1",
    reason="set HM_TEST_INSTALLER=1 for a real install (network, a few minutes)",
)


def _load_installer():
    spec = importlib.util.spec_from_file_location("hivemind_install_script", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


inst = _load_installer()


@pytest.fixture(autouse=True)
def _never_the_real_machine(tmp_path_factory, monkeypatch):
    """The default folders point into a temp folder, and the real PATH editors
    fail the test: every test hands the installer a fake one."""
    machine = tmp_path_factory.mktemp("machine")
    for name in ("LOCALAPPDATA", "HOME", "USERPROFILE"):
        monkeypatch.setenv(name, str(machine))
    # With USERPROFILE moved, pip on Windows puts its cache in the current
    # folder, the checkout: give it one here instead.
    monkeypatch.setenv("PIP_CACHE_DIR", str(machine / "pip-cache"))

    def refuse(*_args, **_kwargs):
        raise AssertionError("a test reached the real PATH or registry")

    for name in ("read_user_path", "write_user_path", "read_machine_path"):
        monkeypatch.setattr(inst.Registry, name, refuse)
    monkeypatch.setattr(inst, "broadcast_environment_change", refuse)


class FakeRegistry:
    """The two PATH values, in memory."""

    def __init__(self, user: str = "", kind: int = inst.REG_EXPAND_SZ, machine: str = "") -> None:
        self.user, self.kind, self.machine = user, kind, machine
        self.writes: list[tuple[str, int]] = []

    def read_user_path(self) -> tuple[str, int]:
        return self.user, self.kind

    def write_user_path(self, value: str, kind: int) -> None:
        self.user, self.kind = value, kind
        self.writes.append((value, kind))

    def read_machine_path(self) -> str:
        return self.machine


def _editor(registry: FakeRegistry, notes: list[str] | None = None):
    notes = [] if notes is None else notes
    return inst.WindowsUserPath(registry, lambda: notes.append("sent"))


def _env(**overrides: str) -> dict[str, str]:
    """This environment minus what would steer Python elsewhere: the test run
    puts src/ on PYTHONPATH, and a dev shell may have a venv active."""
    drop = {"PYTHONPATH", "PYTHONHOME", "PYTHONSTARTUP", "VIRTUAL_ENV"}
    env = {k: v for k, v in os.environ.items() if k.upper() not in drop}
    for key, value in overrides.items():
        # Windows names are case-insensitive; os.environ keeps them upper-case.
        env[key.upper() if WINDOWS else key] = value
    return env


def _run(args: list[str], env: dict[str, str] | None = None, timeout: float = 120,
         cwd: Path | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        args, check=False, capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=timeout, stdin=subprocess.DEVNULL, env=env or _env(), cwd=cwd,
    )


def _places(tmp_path: Path) -> list[str]:
    return ["--prefix", str(tmp_path / "prefix"), "--bin-dir", str(tmp_path / "bin")]


def _main(*args: str, user_path=None) -> tuple[int, str]:
    """install.py's main() in this process, its output as text."""
    stream = io.StringIO()
    editor = user_path if user_path is not None else _editor(FakeRegistry())
    code = inst.main(list(args), out=inst.Output(stream), user_path=editor)
    return code, stream.getvalue()


def _installer(tmp_path: Path, *args: str, user_path=None):
    stream = io.StringIO()
    options = inst.parse_args([*_places(tmp_path), *args])
    return inst.Installer(options, inst.Output(stream), user_path), stream


def _package_files() -> list[Path]:
    return sorted(
        p for p in PACKAGE.rglob("*")
        if p.is_file() and "__pycache__" not in p.parts and p.suffix not in {".pyc", ".pyo"}
    )


# ── hm --version ─────────────────────────────────────────────────────────


def test_hm_version_prints_the_package_version() -> None:
    result = CliRunner().invoke(app, ["--version"])

    assert result.exit_code == 0
    assert result.output.strip() == f"HiveMind {hivemind.__version__}"


# ── the scripts as files ─────────────────────────────────────────────────


@pytest.mark.parametrize("script", [SCRIPT, CMD, SH], ids=lambda p: p.name)
def test_installer_scripts_are_plain_ascii(script: Path) -> None:
    # cmd.exe reads a batch file in the console code page, and an old
    # Python reads a script without an encoding line as ASCII or UTF-8.
    for number, line in enumerate(script.read_bytes().splitlines(), 1):
        assert line.isascii(), f"{script.name} line {number} is not plain ASCII"


def test_install_sh_has_unix_line_endings() -> None:
    # A carriage return makes sh read `fi\r`: .gitattributes pins LF.
    assert b"\r" not in SH.read_bytes()


def test_install_cmd_has_windows_line_endings() -> None:
    # cmd.exe misreads labels and long lines in a batch file without CRLF.
    data = CMD.read_bytes()
    assert data.count(b"\n") == data.count(b"\r\n") > 0


def test_install_py_parses_on_an_old_python() -> None:
    # On a Python older than 3.10 the script must still run far enough to
    # hand over to a newer one, or to say how to get one. 3.7 is the oldest
    # grammar ast still checks.
    ast.parse(SCRIPT.read_text(encoding="ascii"), feature_version=(3, 7))


# ── the user PATH on Windows (a fake registry) ───────────────────────────


def test_windows_path_add_appends_and_keeps_the_other_entries_as_stored() -> None:
    registry = FakeRegistry(r"%USERPROFILE%\tools;C:\Other")
    notes: list[str] = []

    where = _editor(registry, notes).add(r"C:\Users\me\.local\bin")

    assert where == "registry"
    assert registry.user == r"%USERPROFILE%\tools;C:\Other;C:\Users\me\.local\bin"
    assert registry.kind == inst.REG_EXPAND_SZ
    assert notes == ["sent"]  # new terminals hear about it


def test_windows_path_add_keeps_a_plain_string_value_plain() -> None:
    registry = FakeRegistry("C:\\Other;", kind=inst.REG_SZ)

    _editor(registry).add(r"C:\Users\me\.local\bin")

    assert registry.writes == [(r"C:\Other;C:\Users\me\.local\bin", inst.REG_SZ)]


def test_windows_path_add_to_an_empty_user_path() -> None:
    registry = FakeRegistry("")

    _editor(registry).add(r"C:\Users\me\.local\bin")

    assert registry.user == r"C:\Users\me\.local\bin"


@pytest.mark.parametrize("entry", [
    r"C:\Users\me\.local\bin",
    "c:\\users\\ME\\.local\\bin\\",
    r"%HM_TEST_PROFILE%\.local\bin",
])
def test_windows_path_add_leaves_a_path_that_has_the_folder(entry: str, monkeypatch) -> None:
    monkeypatch.setenv("HM_TEST_PROFILE", r"C:\Users\me")
    registry = FakeRegistry("C:\\Other;" + entry)
    notes: list[str] = []

    assert _editor(registry, notes).add(r"C:\Users\me\.local\bin") is None
    assert registry.writes == [] and notes == []


def test_windows_path_add_skips_a_folder_on_the_machine_path() -> None:
    registry = FakeRegistry("C:\\Other", machine=r"C:\Windows;C:\Users\me\.local\bin")

    assert _editor(registry).add(r"C:\Users\me\.local\bin") is None
    assert registry.writes == []


def test_windows_path_remove_takes_out_only_that_folder() -> None:
    registry = FakeRegistry(r"%USERPROFILE%\tools;;C:\Users\me\.local\bin;C:\Other;")
    notes: list[str] = []
    editor = _editor(registry, notes)

    assert editor.remove(r"C:\Users\me\.local\bin") is True
    assert registry.user == r"%USERPROFILE%\tools;;C:\Other;"
    assert registry.kind == inst.REG_EXPAND_SZ
    assert notes == ["sent"]
    assert editor.remove(r"C:\Users\me\.local\bin") is False
    assert len(registry.writes) == 1


# ── the PATH line on macOS and Linux ─────────────────────────────────────


def _shell_editor(home: Path, shell: str, system: str = "Linux", path: str = "/usr/bin"):
    return inst.ShellUserPath(home=home, shell=shell, system=system, environ={"PATH": path})


def test_shell_path_adds_one_block_and_removes_it_cleanly(tmp_path: Path) -> None:
    rc = tmp_path / ".zshrc"
    rc.write_text("export EDITOR=vim\n", encoding="utf-8")
    editor = _shell_editor(tmp_path, "/bin/zsh")

    where = editor.add("/home/me/.local/bin")

    assert where == str(rc)
    text = rc.read_text(encoding="utf-8")
    assert text.startswith("export EDITOR=vim\n")
    assert text.count(inst.BLOCK_START) == text.count(inst.BLOCK_END) == 1
    assert 'export PATH="/home/me/.local/bin:$PATH"' in text
    assert editor.add("/home/me/.local/bin") is None  # once only
    assert editor.remove("/home/me/.local/bin", where) is True
    assert rc.read_text(encoding="utf-8") == "export EDITOR=vim\n"


def test_shell_path_leaves_a_folder_that_is_already_on_path(tmp_path: Path) -> None:
    folder = str(tmp_path / "bin")
    editor = _shell_editor(tmp_path, "/bin/bash", path=os.pathsep.join(["/usr/bin", folder]))

    assert editor.add(folder) is None
    assert not (tmp_path / ".bashrc").exists()


def test_shell_path_on_macos_bash_keeps_using_an_existing_profile(tmp_path: Path) -> None:
    # A new .bash_profile would stop a login shell from reading .profile.
    (tmp_path / ".profile").write_text("# mine\n", encoding="utf-8")
    editor = _shell_editor(tmp_path, "/bin/bash", system="Darwin")

    assert editor.add("/Users/me/.local/bin") == str(tmp_path / ".profile")
    assert not (tmp_path / ".bash_profile").exists()


def test_shell_path_for_fish_is_a_file_of_its_own(tmp_path: Path) -> None:
    editor = _shell_editor(tmp_path, "/usr/bin/fish")

    where = editor.add("/home/me/.local/bin")

    assert where == str(tmp_path / ".config" / "fish" / "conf.d" / "hivemind.fish")
    assert 'set -gx PATH "/home/me/.local/bin" $PATH' in Path(where).read_text(encoding="utf-8")
    assert editor.remove("/home/me/.local/bin", where) is True
    assert not Path(where).exists()


def _sh() -> str:
    # `sh` first: on Windows, `bash` can be WSL's launcher with no Linux behind it.
    for name in ("sh", "bash"):
        exe = shutil.which(name)
        if not exe:
            continue
        try:
            if _run([exe, "-c", "exit 0"], timeout=30).returncode == 0:
                return exe
        except (OSError, subprocess.TimeoutExpired):
            continue
    pytest.skip("no working sh")


def test_shell_path_line_works_in_sh_with_awkward_folder_names(tmp_path: Path) -> None:
    folder = '/opt/my "odd" $dir `x`'
    editor = _shell_editor(tmp_path, "/bin/sh")
    rc = Path(editor.add(folder))

    # Read twice, as nested shells do: the folder goes on PATH once.
    script = '. "$1"; . "$1"; printf "%s" "$PATH"'
    result = _run([_sh(), "-c", script, "sh", rc.as_posix()])

    assert result.returncode == 0, result.stderr
    assert result.stdout.startswith(folder + ":")
    assert result.stdout.count(folder) == 1


# ── where HiveMind comes from ────────────────────────────────────────────


def test_find_source_uses_the_checkout_around_the_script() -> None:
    source = inst.find_source(here=SCRIPT.parent)

    assert (source.kind, source.path) == ("source", REPO)


def test_find_source_uses_wheels_next_to_the_script(tmp_path: Path) -> None:
    (tmp_path / "hivemind_memory-1.0-py3-none-any.whl").write_bytes(b"")

    source = inst.find_source(here=tmp_path)

    assert (source.kind, source.path) == ("folder", tmp_path)


def test_find_source_from_the_option(tmp_path: Path) -> None:
    wheel = tmp_path / "hivemind_memory-1.0-py3-none-any.whl"
    wheel.write_bytes(b"")
    other = tmp_path / "typer-0.9-py3-none-any.whl"
    other.write_bytes(b"")

    assert inst.find_source(str(wheel)).kind == "wheel"
    assert inst.find_source(str(tmp_path)).kind == "folder"
    assert inst.find_source(str(REPO)).kind == "source"
    for wrong in (other, tmp_path / "missing.whl", tmp_path / "missing"):
        with pytest.raises(inst.Stop, match="Can't install HiveMind from"):
            inst.find_source(str(wrong))


def test_find_source_with_nothing_to_install(tmp_path: Path) -> None:
    with pytest.raises(inst.Stop, match="Can't find HiveMind to install"):
        inst.find_source(here=tmp_path / "scripts")


# ── which Python ─────────────────────────────────────────────────────────


def test_store_and_old_pythons_are_not_used() -> None:
    store = inst.PythonInfo(
        (3, 12),
        r"C:\Users\me\AppData\Local\Microsoft\WindowsApps"
        r"\PythonSoftwareFoundation.Python.3.12_qbz5n2kfra8p0\python.exe",
        r"C:\Program Files\WindowsApps\PythonSoftwareFoundation.Python.3.12_3.12.2800.0_x64__qbz5",
    )
    old = inst.PythonInfo((3, 9), r"C:\Python39\python.exe", r"C:\Python39")
    good = inst.PythonInfo((3, 10), r"C:\Python310\python.exe", r"C:\Python310")

    assert store.from_store and not store.usable
    assert not old.from_store and not old.usable
    assert good.usable


def test_an_old_python_hands_over_to_a_newer_one(tmp_path: Path) -> None:
    calls: list[list[str]] = []

    code = inst.relaunch(
        ["--skip-setup"], candidates=[[str(tmp_path / ("missing" + EXE))], [sys.executable]],
        call=lambda command: calls.append(command) or 7, out=inst.Output(io.StringIO()))

    assert code == 7
    [command] = calls
    assert os.path.samefile(command[0], sys.executable)
    assert command[1:] == [str(SCRIPT), "--skip-setup"]


def test_an_old_python_with_no_newer_one_says_how_to_get_one(tmp_path: Path) -> None:
    stream = io.StringIO()
    missing = str(tmp_path / ("missing" + EXE))

    # A Python named with --python is the only one tried.
    code = inst.relaunch(["--python", missing], candidates=[[sys.executable]],
                         call=lambda command: pytest.fail(f"ran {command}"),
                         out=inst.Output(stream))

    assert code == 1
    assert "HiveMind needs Python 3.10 or later" in stream.getvalue()
    assert "Run this installer again" in stream.getvalue()


def test_programs_run_without_what_would_steer_their_python_elsewhere(monkeypatch) -> None:
    for name in ("PYTHONPATH", "PYTHONHOME", "VIRTUAL_ENV", "__PYVENV_LAUNCHER__"):
        monkeypatch.setenv(name, "elsewhere")

    env = inst.child_env()

    assert not {k.upper() for k in env} & {"PYTHONPATH", "PYTHONHOME", "VIRTUAL_ENV",
                                           "__PYVENV_LAUNCHER__"}
    assert env["PIP_USER"] == "0"


# ── the installer, short of pip ──────────────────────────────────────────


def test_unknown_options_are_refused() -> None:
    with pytest.raises(SystemExit) as exit_:
        inst.parse_args(["--frobnicate"])

    assert exit_.value.code == 2


def test_uninstall_with_nothing_installed(tmp_path: Path) -> None:
    code, output = _main("--uninstall", *_places(tmp_path))

    assert code == 0, output
    assert "Nothing to remove" in output
    assert list(tmp_path.iterdir()) == []


def test_uninstall_leaves_an_hm_that_is_not_ours(tmp_path: Path) -> None:
    other = tmp_path / "bin" / ("hm" + EXE)
    other.parent.mkdir()
    other.write_bytes(b"someone else's hm")

    code, output = _main("--uninstall", *_places(tmp_path))

    assert code == 0, output
    assert "Nothing to remove" in output
    assert other.read_bytes() == b"someone else's hm"


@pytest.mark.parametrize("other_tool", [False, True], ids=["bin-empty", "bin-shared"])
def test_uninstall_removes_only_what_the_install_added(tmp_path: Path, other_tool: bool) -> None:
    bin_dir = tmp_path / "bin"
    venv = tmp_path / "prefix" / "venv"
    (venv / ("Scripts" if WINDOWS else "bin")).mkdir(parents=True)
    (venv / "pyvenv.cfg").write_text("home = x\n", encoding="utf-8")
    bin_dir.mkdir()
    hm = bin_dir / ("hm" + EXE)
    if WINDOWS:  # pip's hm.exe names the environment's Python inside it
        hm.write_bytes(b"MZ launcher #!" + str(venv / "Scripts" / "python.exe").encode())
    else:
        hm.symlink_to(venv / "bin" / "hm")
    if other_tool:
        (bin_dir / "tool").write_bytes(b"")
    (tmp_path / "prefix" / inst.MARKER).write_text(
        json.dumps({"folder": str(bin_dir), "where": "registry"}), encoding="utf-8")
    registry = FakeRegistry(r"C:\Other;" + str(bin_dir))

    code, output = _main("--uninstall", *_places(tmp_path), user_path=_editor(registry))

    assert code == 0, output
    assert not (tmp_path / "prefix").exists()
    assert not os.path.lexists(hm)
    if other_tool:  # the folder still has a use: it stays on PATH
        assert registry.writes == []
        assert (bin_dir / "tool").exists()
    else:
        assert registry.user == r"C:\Other"


def test_install_refuses_a_folder_in_the_way(tmp_path: Path) -> None:
    wheel = tmp_path / "hivemind_memory-0.0.1-py3-none-any.whl"
    wheel.write_bytes(b"")
    stranger = tmp_path / "prefix" / "venv" / "notes.txt"
    stranger.parent.mkdir(parents=True)
    stranger.write_text("mine", encoding="utf-8")

    code, output = _main("--from", str(wheel), *_places(tmp_path), "--skip-setup")

    assert code == 1
    assert "is in the way" in output
    assert stranger.read_text(encoding="utf-8") == "mine"


def test_path_step_records_what_it_added_for_the_uninstaller(tmp_path: Path) -> None:
    registry = FakeRegistry(r"C:\Other")
    installer, _ = _installer(tmp_path, user_path=_editor(registry))

    assert installer.update_path() is True  # this terminal started before the change

    assert registry.user == r"C:\Other;" + str(tmp_path / "bin")
    marker = json.loads((tmp_path / "prefix" / inst.MARKER).read_text(encoding="utf-8"))
    assert marker == {"folder": str(tmp_path / "bin"), "where": "registry"}


def test_path_step_with_no_path_touches_nothing(tmp_path: Path) -> None:
    registry = FakeRegistry(r"C:\Other")
    installer, stream = _installer(tmp_path, "--no-path", user_path=_editor(registry))

    assert installer.update_path() is False

    assert registry.writes == []
    assert "Left your PATH alone" in stream.getvalue()
    assert not (tmp_path / "prefix").exists()


def test_path_step_warns_and_goes_on_when_path_cannot_change(tmp_path: Path) -> None:
    class Unreadable(FakeRegistry):
        def read_user_path(self):
            raise OSError("the user PATH is not stored as text")

    installer, stream = _installer(tmp_path, user_path=_editor(Unreadable()))

    assert installer.update_path() is False
    assert "Could not add" in stream.getvalue()


@contextlib.contextmanager
def _held_open(path: Path):
    """Hold a file the way Windows holds a running program's .exe."""
    import ctypes
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                                     ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD,
                                     wintypes.HANDLE]
    kernel32.CreateFileW.restype = wintypes.HANDLE
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    # GENERIC_READ, no sharing, OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL
    handle = kernel32.CreateFileW(str(path), 0x80000000, 0, None, 3, 0x80, None)
    if handle in (None, ctypes.c_void_p(-1).value):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        yield
    finally:
        kernel32.CloseHandle(handle)


@windows_only
def test_a_running_hivemind_blocks_uninstall(tmp_path: Path) -> None:
    venv = tmp_path / "prefix" / "venv"
    (venv / "Scripts").mkdir(parents=True)
    (venv / "pyvenv.cfg").write_text("home = x\n", encoding="utf-8")
    server = venv / "Scripts" / "hm-mcp.exe"
    server.write_bytes(b"MZ")

    with _held_open(server):
        code, output = _main("--uninstall", *_places(tmp_path), "--skip-setup")

    assert code == 1
    assert "HiveMind is running right now" in output
    assert "Close Claude Code" in output
    assert server.exists()
    assert inst.locked_files(inst.Layout(tmp_path / "prefix", tmp_path / "bin")) == []


# ── a whole install, with a stand-in HiveMind ────────────────────────────

FAKE_HM = '''\
import os
import sys


def main():
    args = sys.argv[1:]
    if args == ["--version"]:
        print("HiveMind 0.0.1 (fake)")
        return 0
    if args[:1] == ["setup"] and "--help" in args:
        print("Usage: hm setup [--remove]")
        return 0
    if args[:1] == ["setup"]:
        with open(os.environ["FAKE_HM_LOG"], "a") as log:
            log.write(" ".join(args) + "\\n")
        return 0
    return 2
'''


def _fake_wheel(folder: Path, version: str = "0.0.1") -> Path:
    """A hivemind-memory wheel whose hm only logs what it is asked to do."""
    name = f"hivemind_memory-{version}"
    files = {
        "fake_hm.py": FAKE_HM,
        f"{name}.dist-info/METADATA":
            f"Metadata-Version: 2.1\nName: hivemind-memory\nVersion: {version}\n",
        f"{name}.dist-info/WHEEL":
            "Wheel-Version: 1.0\nGenerator: test\nRoot-Is-Purelib: true\nTag: py3-none-any\n",
        f"{name}.dist-info/entry_points.txt": "[console_scripts]\nhm = fake_hm:main\n",
    }
    record = []
    for path, text in files.items():
        digest = hashlib.sha256(text.encode()).digest()
        record.append(f"{path},sha256={base64.urlsafe_b64encode(digest).rstrip(b'=').decode()},"
                      f"{len(text.encode())}")
    files[f"{name}.dist-info/RECORD"] = "\n".join([*record, f"{name}.dist-info/RECORD,,"]) + "\n"
    folder.mkdir(parents=True, exist_ok=True)
    wheel = folder / f"{name}-py3-none-any.whl"
    with zipfile.ZipFile(wheel, "w") as archive:
        for path, text in files.items():
            archive.writestr(path, text)
    return wheel


def test_install_update_and_uninstall_from_a_folder_of_wheels(tmp_path: Path, monkeypatch) -> None:
    """install.py for real, offline: its own Python environment, pip, the hm
    command and hm setup, with a stand-in wheel and a fake registry."""
    wheels = tmp_path / "wheels"
    _fake_wheel(wheels)
    log = tmp_path / "setup.log"
    monkeypatch.setenv("FAKE_HM_LOG", str(log))
    elsewhere = tmp_path / "elsewhere"  # another hm, first on the PATH
    elsewhere.mkdir()
    (elsewhere / ("hm" + EXE)).write_bytes(b"")
    (elsewhere / ("hm" + EXE)).chmod(0o755)
    registry = FakeRegistry(r"C:\Other", machine=str(elsewhere))
    notes: list[str] = []
    editor = _editor(registry, notes)
    bin_dir = tmp_path / "bin"
    hm = bin_dir / ("hm" + EXE)
    args = ["--from", str(wheels), *_places(tmp_path)]

    code, first = _main(*args, user_path=editor)

    assert code == 0, first
    assert first.rstrip().endswith(DONE)
    assert "Installed HiveMind 0.0.1." in first
    assert _run([str(hm), "--version"]).stdout.strip() == "HiveMind 0.0.1 (fake)"
    assert registry.user == r"C:\Other;" + str(bin_dir)
    assert notes == ["sent"]
    assert "Another hm comes first on your PATH" in first
    assert log.read_text().splitlines() == ["setup"]

    code, again = _main(*args, user_path=editor)

    assert code == 0, again
    assert "Updating HiveMind" in again
    assert len(registry.writes) == 1 and notes == ["sent"]  # PATH as it was
    assert log.read_text().splitlines() == ["setup", "setup"]

    code, gone = _main("--uninstall", *_places(tmp_path), user_path=editor)

    assert code == 0, gone
    assert log.read_text().splitlines() == ["setup", "setup", "setup --remove"]
    assert not (tmp_path / "prefix").exists()
    assert not os.path.lexists(hm)
    assert registry.user == r"C:\Other"
    assert notes == ["sent", "sent"]


# ── install.cmd and install.sh find a Python 3 ───────────────────────────


@windows_only
def test_install_cmd_runs_install_py_with_the_same_options(tmp_path: Path) -> None:
    places = [*_places(tmp_path), "--no-path", "--skip-setup"]

    nothing = _run([str(CMD), "--uninstall", *places])
    missing = _run([str(CMD), "--from", str(tmp_path / "missing.whl"), *places])

    assert nothing.returncode == 0, nothing.stdout + nothing.stderr
    assert "Nothing to remove" in nothing.stdout
    assert missing.returncode == 1, missing.stdout + missing.stderr
    assert "Can't install HiveMind from" in missing.stdout


@windows_only
def test_install_cmd_finds_python_on_path_but_skips_windowsapps(tmp_path: Path) -> None:
    system32 = str(Path(os.environ["SystemRoot"]) / "System32")  # no py.exe there
    places = [*_places(tmp_path), "--no-path", "--skip-setup"]
    found = {}
    for name, folder in (("plain", tmp_path / "Python"),
                         ("store", tmp_path / "Microsoft" / "WindowsApps" / "Python")):
        made = _run([sys.executable, "-m", "venv", "--without-pip", str(folder)], timeout=300)
        assert made.returncode == 0, made.stdout + made.stderr
        env = _env(PATH=os.pathsep.join([str(folder / "Scripts"), system32]))
        found[name] = _run([str(CMD), "--uninstall", *places], env=env)

    assert found["plain"].returncode == 0, found["plain"].stdout + found["plain"].stderr
    assert "Nothing to remove" in found["plain"].stdout
    assert found["store"].returncode == 1
    assert "this computer has none" in found["store"].stdout
    assert "python.org" in found["store"].stdout


def _fake_pythons(folder: Path, **scripts: str) -> dict[str, str]:
    """Shell scripts named like Pythons, first on PATH: the wrapper runs them."""
    folder.mkdir()
    for name, body in scripts.items():
        (folder / name).write_bytes(f"#!/bin/sh\n{body}\n".encode())
        (folder / name).chmod(0o755)
    return _env(PATH=os.pathsep.join([str(folder), os.environ.get("PATH", "")]))


def test_install_sh_syntax() -> None:
    result = _run([_sh(), "-n", SH.as_posix()])

    assert result.returncode == 0, result.stdout + result.stderr


def test_install_sh_runs_install_py_with_python_3(tmp_path: Path) -> None:
    python = Path(sys.executable).as_posix()
    env = _fake_pythons(tmp_path / "fake", python3=f'exec "{python}" "$@"')
    places = [*_places(tmp_path), "--no-path", "--skip-setup"]

    nothing = _run([_sh(), SH.as_posix(), "--uninstall", *places], env=env)
    missing = _run([_sh(), SH.as_posix(), "--from", str(tmp_path / "missing.whl"), *places],
                   env=env)

    assert nothing.returncode == 0, nothing.stdout + nothing.stderr
    assert "Nothing to remove" in nothing.stdout
    assert missing.returncode == 1, missing.stdout + missing.stderr
    assert "Can't install HiveMind from" in missing.stdout


def test_install_sh_explains_how_to_get_python_when_there_is_none(tmp_path: Path) -> None:
    env = _fake_pythons(tmp_path / "fake", python3="exit 1", python="exit 1")

    result = _run([_sh(), SH.as_posix(), "--uninstall"], env=env)

    assert result.returncode == 1
    assert "this computer has none" in result.stdout


# ── the wheel ────────────────────────────────────────────────────────────


def test_no_package_file_is_ignored_by_git() -> None:
    """hatchling leaves out of the wheel whatever the root .gitignore matches.

    A template named plan.md, say, matches "*plan*.md" there: it would work
    from a checkout and be missing from every install."""
    git = shutil.which("git")
    if not git or not (REPO / ".git").exists():
        pytest.skip("needs a git checkout")
    paths = [p.relative_to(REPO).as_posix() for p in _package_files()]

    result = subprocess.run(
        [git, "check-ignore", "--no-index", "--verbose", "--stdin"],
        cwd=REPO, input="\n".join(paths) + "\n", capture_output=True, text=True, check=False,
        timeout=60,
    )

    assert result.returncode in (0, 1), result.stderr
    ignored = []
    for line in result.stdout.splitlines():
        rule, _, path = line.partition("\t")
        source, _, pattern = rule.partition(":")
        pattern = pattern.partition(":")[2]
        if source == ".gitignore" and not pattern.startswith("!"):
            ignored.append(f"{path}  (matches {pattern!r})")
    assert not ignored, "these package files would be left out of the wheel:\n" + "\n".join(ignored)


def _wheel_to_check(tmp_path: Path) -> Path:
    """HM_TEST_WHEEL (a wheel, or a folder holding one) when it is set, so a
    wheel built elsewhere can be checked without installing build tools
    here; else one built now, sdist first and the wheel from the sdist,
    which is what a release goes through."""
    given = os.environ.get("HM_TEST_WHEEL")
    if given:
        path = Path(given)
        wheels = [path] if path.is_file() else sorted(path.glob("hivemind_memory-*.whl"))
    else:
        result = _run(
            [sys.executable, "-m", "build", "--no-isolation", "--skip-dependency-check",
             "--outdir", str(tmp_path), str(REPO)],
            timeout=600,
        )
        assert result.returncode == 0, result.stdout[-3000:] + result.stderr[-3000:]
        wheels = list(tmp_path.glob("hivemind_memory-*.whl"))
    assert len(wheels) == 1, wheels
    return wheels[0]


@pytest.mark.skipif(
    not os.environ.get("HM_TEST_WHEEL")
    and not all(importlib.util.find_spec(name) for name in ("build", "hatchling")),
    reason="needs a built wheel in HM_TEST_WHEEL, or the build and hatchling packages",
)
def test_wheel_ships_every_package_file_and_the_three_commands(tmp_path: Path) -> None:
    dist_info = f"hivemind_memory-{hivemind.__version__}.dist-info"
    package = {f"hivemind/{p.relative_to(PACKAGE).as_posix()}": p for p in _package_files()}
    with zipfile.ZipFile(_wheel_to_check(tmp_path)) as wheel:
        names = set(wheel.namelist())
        metadata = wheel.read(f"{dist_info}/METADATA").decode("utf-8")
        entry_points = wheel.read(f"{dist_info}/entry_points.txt").decode("utf-8")
        # Each file as it is in the source: a wheel built before a change fails.
        stale = sorted(n for n, p in package.items() if n in names and wheel.read(n) != p.read_bytes())

    expected = set(package)
    assert not expected - names, f"missing from the wheel: {sorted(expected - names)}"
    assert not stale, f"older than the source: {stale}"
    from hivemind.dashboard.pages import simple_assets

    prefix = "hivemind/dashboard/assets/"
    assets = {n[len(prefix):] for n in names if n.startswith(prefix)}
    assert assets >= {
        "index.html", "index.js", "project.html", "project.js", "common.js", "util.js", "markdown.js",
        "dashboard.css", "message.html", "logo.svg", "favicon.svg", *simple_assets()}
    stray = sorted(n for n in names if not n.startswith(("hivemind/", f"{dist_info}/")))
    assert not stray, f"not part of the package: {stray}"
    assert "Name: hivemind-memory" in metadata
    assert f"Version: {hivemind.__version__}" in metadata
    for line in ("hm = hivemind.cli:main", "hm-mcp = hivemind.mcp_server:main",
                 "hm-edit-hook = hivemind.edit_hook:main"):
        assert line in entry_points


# ── the real package (HM_TEST_INSTALLER=1) ───────────────────────────────


def _scratch_home(tmp_path: Path) -> tuple[Path, dict[str, str]]:
    """A home folder of its own, so nothing reads or writes the real one."""
    home = tmp_path / "home"
    home.mkdir(parents=True)
    env = _env(HIVEMIND_HOME=str(home / ".hivemind"), HOME=str(home), USERPROFILE=str(home))
    for name in ("CLAUDE_PID", "CLAUDE_CODE_SESSION_ID"):
        env.pop(name, None)
    return home, env


def _assert_hm_runs(hm: Path, tmp_path: Path) -> None:
    home, env = _scratch_home(tmp_path)
    version = _run([str(hm), "--version"], env=env, cwd=home)
    assert version.stdout.strip() == f"HiveMind {hivemind.__version__}", version.stderr
    assert _run([str(hm), "--help"], env=env, cwd=home).returncode == 0


def _assert_mcp_server_answers(server: Path, tmp_path: Path) -> None:
    """The installed hm-mcp answers an MCP initialize and lists its tools."""
    home, env = _scratch_home(tmp_path / "mcp")
    proc = subprocess.Popen(
        [str(server)], cwd=home, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
        stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace",
    )
    lines: queue.Queue[str] = queue.Queue()
    threading.Thread(target=lambda: [lines.put(line) for line in proc.stdout],
                     daemon=True).start()

    def ask(message: dict, seconds: float = 30) -> dict:
        proc.stdin.write(json.dumps(message) + "\n")
        proc.stdin.flush()
        deadline = time.time() + seconds
        while time.time() < deadline:
            try:
                reply = json.loads(lines.get(timeout=0.2))
            except (queue.Empty, ValueError):
                continue
            if reply.get("id") == message["id"]:
                return reply
        pytest.fail(f"hm-mcp gave no answer to {message['method']}")

    try:
        init = ask({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
            "protocolVersion": "2024-11-05", "capabilities": {},
            "clientInfo": {"name": "installer-test", "version": "0"}}})
        assert "serverInfo" in init["result"]
        proc.stdin.write(json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}) + "\n")
        tools = ask({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
        assert tools["result"]["tools"]
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()


@full_install
def test_real_install_update_and_uninstall(tmp_path: Path) -> None:
    places = [*_places(tmp_path), "--no-path", "--skip-setup"]
    hm = tmp_path / "bin" / ("hm" + EXE)
    server = tmp_path / "prefix" / "venv" / ("Scripts" if WINDOWS else "bin") / ("hm-mcp" + EXE)

    first = _run([sys.executable, str(SCRIPT), *places], timeout=1800)
    assert first.returncode == 0, first.stdout + first.stderr
    assert first.stdout.rstrip().endswith(DONE)
    _assert_hm_runs(hm, tmp_path / "first")
    _assert_mcp_server_answers(server, tmp_path)

    again = _run([sys.executable, str(SCRIPT), *places], timeout=1800)
    assert again.returncode == 0, again.stdout + again.stderr
    assert "Updating HiveMind" in again.stdout
    _assert_hm_runs(hm, tmp_path / "again")

    gone = _run([sys.executable, str(SCRIPT), "--uninstall", *places])
    assert gone.returncode == 0, gone.stdout + gone.stderr
    assert not (tmp_path / "prefix").exists()
    assert not os.path.lexists(hm)  # a symlink outside Windows: dangling counts
