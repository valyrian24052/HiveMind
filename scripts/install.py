#!/usr/bin/env python3
"""Install HiveMind for this user, or remove it again.

Windows:       double-click install.cmd, or run   py -3 install.py
macOS, Linux:  run   sh install.sh   or   python3 install.py

    install.py                install HiveMind, or update it
    install.py --uninstall    remove it; project memory is kept
    install.py --help         every option

HiveMind gets a Python environment of its own. The hm command goes in
~/.local/bin, and that folder goes on your PATH. This script uses only
Python's standard library.
"""

# Keep this file plain ASCII, without annotations, in the grammar Python 3.6
# reads (f-strings yes, := no): on an old Python it must still run far
# enough to hand over to a newer one or to say how to get one.

import argparse
import json
import ntpath
import os
import platform
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import traceback
from pathlib import Path

PACKAGE = "hivemind-memory"
WHEEL_GLOB = "hivemind_memory-*.whl"
MIN_PYTHON = (3, 10)
WINDOWS = os.name == "nt"
DONE = "Done. Next: open a project folder and run hm init"
MARKER = "added-to-path.json"
BLOCK_START = "# >>> HiveMind >>>"
BLOCK_END = "# <<< HiveMind <<<"
REG_SZ, REG_EXPAND_SZ = 1, 2  # winreg's value types, without importing winreg
IN_USE = "Close Claude Code, Codex and any window running hm, then run this again."

# Settings that would point the environment's Python or pip somewhere else.
DROP_ENV = {"PYTHONPATH", "PYTHONHOME", "PYTHONSTARTUP", "PYTHONEXECUTABLE",
            "VIRTUAL_ENV", "__PYVENV_LAUNCHER__", "PIP_TARGET", "PIP_PREFIX"}
NETWORK_TROUBLE = re.compile(
    r"NewConnectionError|Failed to establish|ConnectTimeout|ReadTimeout|timed out"
    r"|Max retries|ProxyError|SSLError|CERTIFICATE_VERIFY_FAILED|getaddrinfo"
    r"|NameResolution|name resolution|Network is unreachable", re.IGNORECASE)
MISSING_PARTS = re.compile(
    r"No matching distribution found|Could not find a version that satisfies")
FILE_IN_USE = re.compile(
    r"WinError (5|32)\b|Access is denied|being used by another process")


# ------------------------------------------------------------------ output

class Output:
    """Short, plain lines; colour only on a terminal that shows it."""

    def __init__(self, stream=None):
        self.stream = stream or sys.stdout
        self.colour = _wants_colour(self.stream)

    def _paint(self, text, code):
        return f"\033[{code}m{text}\033[0m" if self.colour else text

    def line(self, text=""):
        try:
            print(text, file=self.stream)
        except UnicodeEncodeError:  # a folder name this console can't show
            encoding = getattr(self.stream, "encoding", None) or "ascii"
            print(text.encode(encoding, "replace").decode(encoding), file=self.stream)
        self.stream.flush()

    def title(self, text):
        self.line(self._paint(text, "36"))

    def step(self, text):
        self.line("  " + text)

    def detail(self, text):
        self.line("    " + text)

    def warn(self, text):
        self.line(self._paint("  " + text, "33"))

    def good(self, text):
        self.line(self._paint(text, "32"))

    def bad(self, text):
        self.line(self._paint(text, "31"))


def _wants_colour(stream):
    if os.environ.get("NO_COLOR") or not getattr(stream, "isatty", None) or not stream.isatty():
        return False
    if not WINDOWS:
        return True
    try:  # a Windows console shows colour once virtual terminal mode is on
        import ctypes
        kernel32 = ctypes.WinDLL("kernel32")
        kernel32.GetStdHandle.restype = ctypes.c_void_p
        kernel32.GetConsoleMode.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_ulong)]
        kernel32.SetConsoleMode.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
        handle = kernel32.GetStdHandle(-11)
        mode = ctypes.c_ulong()
        if not kernel32.GetConsoleMode(handle, ctypes.byref(mode)):
            return False
        return bool(kernel32.SetConsoleMode(handle, mode.value | 0x0004))
    except Exception:  # noqa: BLE001 - plain text is the safe answer
        return False


class Stop(Exception):
    """A problem the user can act on: what went wrong and what to do next."""

    def __init__(self, message, *advice, **extra):
        Exception.__init__(self, message)
        self.message = message
        self.advice = list(advice)
        self.details = extra.get("details", "")


def python_help():
    if WINDOWS:
        return ["1. Install Python from https://www.python.org/downloads/",
                "   Choose a Python version supported by HiveMind.",
                '2. During setup, tick "Add python.exe to PATH".',
                "3. Run this installer again."]
    if platform.system() == "Darwin":
        return ["1. Install Python from https://www.python.org/downloads/",
                "   (or: brew install python).",
                "2. Run this installer again."]
    return ["1. Install Python 3.10 or later with your package manager,",
            "   for example: sudo apt install python3 python3-venv",
            "2. Run this installer again."]


# ------------------------------------------------------------------ python

def child_env(extra=None):
    """This environment for the programs we start, minus what would steer
    their Python or pip elsewhere."""
    env = {k: v for k, v in os.environ.items() if k.upper() not in DROP_ENV}
    env["PYTHONIOENCODING"] = "utf-8"
    env["PIP_USER"] = "0"  # a pip.ini with user = true breaks installs into a venv
    env.update(extra or {})
    return env


PROBE = ("import sys; print('%d.%d' % sys.version_info[:2]); "
         "print(sys.executable); print(sys.base_prefix)")


class PythonInfo:
    def __init__(self, version, executable, base_prefix):
        self.version = tuple(version)
        self.executable = executable
        self.base_prefix = base_prefix

    @property
    def label(self):
        return f"{self.version[0]}.{self.version[1]}"

    @property
    def from_store(self):
        # Microsoft Store Python writes AppData and the registry into a
        # private copy nothing else sees, so it can't set HiveMind up.
        return store_alias(self.executable) or store_alias(self.base_prefix + "\\")

    @property
    def usable(self):
        return self.version >= MIN_PYTHON and not self.from_store


def current_python():
    return PythonInfo(sys.version_info[:2], sys.executable, sys.base_prefix)


def probe_python(command):
    """What the Python that `command` starts is, or None if it doesn't run."""
    try:
        result = subprocess.run(
            list(command) + ["-c", PROBE], stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL, timeout=60,
            encoding="utf-8", errors="replace", env=child_env(), check=False)
    except Exception:  # noqa: BLE001 - whatever went wrong, that one won't do
        return None
    if result.returncode != 0:
        return None
    lines = [line.strip() for line in result.stdout.splitlines() if line.strip()]
    for i in range(len(lines) - 2):
        match = re.match(r"^(\d+)\.(\d+)$", lines[i])
        if match:
            version = (int(match.group(1)), int(match.group(2)))
            return PythonInfo(version, lines[i + 1], lines[i + 2])
    return None


def _python_folder_key(folder):
    match = re.match(r"^Python3(\d+)(-32)?$", folder.name, re.IGNORECASE)
    return (int(match.group(1)), not match.group(2)) if match else (0, False)


def store_alias(path):
    # WindowsApps holds Microsoft Store Python, or a stub that opens the Store.
    return "\\windowsapps\\" in str(path).lower()


def candidate_pythons():
    """Commands that may start a Python, the likeliest first."""
    found = []
    if WINDOWS:
        if shutil.which("py"):
            found.append(["py", "-3"])  # the newest Python the launcher knows
        for name in ("python", "python3"):
            exe = shutil.which(name)
            if exe and not store_alias(exe):
                found.append([exe])
        roots = []
        if os.environ.get("LOCALAPPDATA"):
            roots.append(Path(os.environ["LOCALAPPDATA"]) / "Programs" / "Python")
        if os.environ.get("ProgramFiles"):
            roots.append(Path(os.environ["ProgramFiles"]))
        for root in roots:
            if root.is_dir():
                for folder in sorted(root.glob("Python3*"), key=_python_folder_key, reverse=True):
                    if (folder / "python.exe").is_file():
                        found.append([str(folder / "python.exe")])
    else:
        names = [f"python3.{minor}" for minor in range(20, 9, -1)] + ["python3", "python"]
        for name in names:
            exe = shutil.which(name)
            if exe:
                found.append([exe])
    return found


def first_usable(commands):
    for command in commands:
        info = probe_python(command)
        if info and info.usable:
            return info
    return None


def _option_value(argv, name):
    for i, arg in enumerate(argv):
        if arg == name and i + 1 < len(argv):
            return argv[i + 1]
        if arg.startswith(name + "="):
            return arg[len(name) + 1:]
    return None


def relaunch(argv, candidates=None, call=None, out=None):
    """This Python is too old: hand over to a newer one, or say how to get one."""
    out = out or Output()
    call = call or subprocess.call
    named = _option_value(argv, "--python")
    if named:
        commands = [[named]]
    else:
        commands = candidate_pythons() if candidates is None else candidates
    newer = first_usable(commands)
    if newer:
        return call([newer.executable, os.path.abspath(__file__)] + list(argv))
    out.line()
    this = f"{sys.version_info[0]}.{sys.version_info[1]}"
    out.bad(f"HiveMind needs Python 3.10 or later. This is Python {this}.")
    for line in python_help():
        out.step(line)
    return 1


def store_python_stop():
    other = first_usable(candidate_pythons())
    if other:
        advice = ["Run it with the Python from python.org instead:",
                  f'"{other.executable}" "{os.path.abspath(__file__)}"']
    else:
        advice = python_help()
    return Stop("This is the Microsoft Store version of Python, which can't set HiveMind up.",
                *advice)


# --------------------------------------------------------------- places

def default_prefix():
    if WINDOWS:
        base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
        return Path(base) / "HiveMind"
    return Path.home() / ".local" / "share" / "hivemind"


def default_bin_dir():
    return Path.home() / ".local" / "bin"


def full_path(value):
    return Path(os.path.abspath(os.path.expanduser(str(value))))


class Layout:
    """Where everything of one install lives."""

    def __init__(self, prefix, bin_dir):
        self.prefix = prefix
        self.bin_dir = bin_dir
        self.venv = prefix / "venv"
        scripts = self.venv / ("Scripts" if WINDOWS else "bin")
        suffix = ".exe" if WINDOWS else ""
        self.python = scripts / ("python" + suffix)
        self.hm = scripts / ("hm" + suffix)
        self.hm_copy = bin_dir / ("hm" + suffix)
        self.log = prefix / "install.log"
        self.marker = prefix / MARKER


def looks_like_venv(folder):
    """pyvenv.cfg, or what a half-finished removal leaves behind."""
    return ((folder / "pyvenv.cfg").is_file()
            or (folder / "Lib" / "site-packages").is_dir()
            or any((folder / "lib").glob("python3*/site-packages")))


def same_place(a, b):
    def norm(value):
        return os.path.normcase(os.path.normpath(os.path.abspath(str(value))))
    return norm(a) == norm(b)


def is_inside(path, folder):
    inner = os.path.normcase(os.path.abspath(str(path)))
    outer = os.path.normcase(os.path.abspath(str(folder)))
    return inner.startswith(outer.rstrip(os.sep) + os.sep)


def on_path(path_value, folder):
    return any(same_place(entry, folder) for entry in path_value.split(os.pathsep) if entry)


def _rmtree(folder):
    def retry(function, path, *_):
        os.chmod(path, stat.S_IWRITE)  # a read-only file, not a locked one
        function(path)
    if sys.version_info >= (3, 12):
        shutil.rmtree(str(folder), onexc=retry)
    else:
        shutil.rmtree(str(folder), onerror=retry)


def remove_path(path):
    """Delete a file or folder, or say what to do while Windows holds it open."""
    try:
        if path.is_dir() and not path.is_symlink():
            _rmtree(path)
        elif path.exists() or path.is_symlink():
            path.unlink()
    except OSError:
        raise Stop(f"Could not remove {path}. Something is still using it.", IN_USE)


def remove_if_empty(folder):
    try:
        folder.rmdir()  # refuses a folder with anything in it
    except OSError:
        pass


def locked_files(layout):
    """Files Windows won't let pip or the uninstaller replace: programs and
    libraries of this install that something running holds open."""
    if not WINDOWS:
        return []  # macOS and Linux replace files in use
    paths = []
    if layout.venv.is_dir():
        paths += sorted((layout.venv / "Scripts").glob("*.exe"))
        for pattern in ("*.pyd", "*.dll"):
            paths += sorted(layout.venv.rglob(pattern))
    if layout.hm_copy.is_file():
        paths.append(layout.hm_copy)
    locked = []
    for path in paths:
        if not os.access(str(path), os.W_OK):
            continue  # read-only, which is not the same as in use
        try:
            with open(str(path), "r+b"):
                pass
        except PermissionError:
            locked.append(path)
        except OSError:
            pass
    return locked


def assert_not_busy(layout):
    if locked_files(layout):
        raise Stop("HiveMind is running right now, so it can't be changed.", IN_USE)


def owns_hm_copy(layout):
    """True when the hm in the bin folder belongs to this install."""
    copy = layout.hm_copy
    if copy.is_symlink():
        try:
            target = os.path.join(str(copy.parent), os.readlink(str(copy)))
        except OSError:
            return False
        return is_inside(target, layout.venv)
    if not WINDOWS or not copy.is_file():
        return False
    try:
        data = copy.read_bytes()
    except OSError:
        return False
    # pip's hm.exe names the environment's Python inside it.
    return str(layout.venv).lower().encode("utf-8") in data.lower()


# ------------------------------------------------------------------ source

class Source:
    """What to install: a source folder, one wheel, or a folder of wheels."""

    def __init__(self, kind, path):
        self.kind = kind  # "source", "wheel" or "folder"
        self.path = path


def is_hivemind_source(folder):
    try:
        text = (folder / "pyproject.toml").read_text(encoding="utf-8")
    except OSError:
        return False
    return re.search(rf'^name\s*=\s*"{re.escape(PACKAGE)}"', text, re.MULTILINE) is not None


def find_source(value=None, here=None):
    if value:
        path = full_path(value)
        if path.is_file() and path.match(WHEEL_GLOB):
            return Source("wheel", path)
        if path.is_dir():
            if is_hivemind_source(path):
                return Source("source", path)
            if any(path.glob(WHEEL_GLOB)):
                return Source("folder", path)
        raise Stop(f"Can't install HiveMind from {value}",
                   "Give --from a HiveMind .whl file, a folder of wheels,",
                   "or a HiveMind source folder.")
    here = here or Path(os.path.abspath(__file__)).parent
    if is_hivemind_source(here.parent):
        return Source("source", here.parent)  # this script in a checkout's scripts folder
    if any(here.glob(WHEEL_GLOB)):
        return Source("folder", here)  # a download folder: script plus wheels
    raise Stop("Can't find HiveMind to install.",
               "Run this from the scripts folder of a HiveMind copy,",
               "or say where HiveMind is with --from PATH.")


# -------------------------------------------------------------------- PATH

def expand(entry):
    return ntpath.expandvars(entry.strip().strip('"'))


def escaped(text, special):
    """text for inside a shell's double quotes: each of special escaped."""
    text = str(text)
    for char in special:  # the backslash comes first in special
        text = text.replace(char, "\\" + char)
    return text


def same_folder(entry, folder):
    """Windows rules: any case, a trailing backslash, %VARIABLES% expanded."""
    left = ntpath.normcase(expand(entry)).rstrip("\\")
    right = ntpath.normcase(str(folder)).rstrip("\\")
    return bool(left) and left == right


def path_list_has(value, folder):
    return any(same_folder(entry, folder) for entry in (value or "").split(";"))


class Registry:
    """The two values Windows builds a new terminal's PATH from."""

    USER_KEY = "Environment"
    MACHINE_KEY = r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment"

    def read_user_path(self):
        """The user PATH as stored, %VARIABLES% unexpanded, and its type."""
        import winreg
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, self.USER_KEY) as key:
                value, kind = winreg.QueryValueEx(key, "Path")
        except FileNotFoundError:
            return "", REG_EXPAND_SZ
        if kind not in (REG_SZ, REG_EXPAND_SZ) or not isinstance(value, str):
            raise OSError("the user PATH is not stored as text")  # leave it alone
        return value, kind

    def write_user_path(self, value, kind):
        import winreg
        with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, self.USER_KEY, 0,
                                winreg.KEY_SET_VALUE) as key:
            winreg.SetValueEx(key, "Path", 0, kind, value)

    def read_machine_path(self):
        import winreg
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, self.MACHINE_KEY) as key:
                return str(winreg.QueryValueEx(key, "Path")[0])
        except OSError:
            return ""


def broadcast_environment_change():
    """Tell Explorer, and so every terminal opened from now on, that the user
    PATH changed. Without this the change waits for the next sign-in."""
    try:
        import ctypes
        from ctypes import wintypes
        send = ctypes.WinDLL("user32").SendMessageTimeoutW
        send.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPCWSTR,
                         wintypes.UINT, wintypes.UINT, ctypes.POINTER(ctypes.c_size_t)]
        send.restype = ctypes.c_ssize_t
        result = ctypes.c_size_t()
        # HWND_BROADCAST, WM_SETTINGCHANGE, SMTO_ABORTIFHUNG, 5 seconds at most
        send(0xFFFF, 0x001A, 0, "Environment", 0x0002, 5000, ctypes.byref(result))
    except Exception:  # noqa: BLE001, S110 - the next sign-in picks the change up
        pass


class WindowsUserPath:
    """The user PATH in HKCU\\Environment, edited as stored: other entries
    keep their %VARIABLES% and the value keeps its registry type."""

    def __init__(self, registry=None, notify=None):
        self.registry = registry if registry is not None else Registry()
        self.notify = notify if notify is not None else broadcast_environment_change

    def add(self, folder):
        """Append folder; returns where for the uninstaller, or None if it was there."""
        value, kind = self.registry.read_user_path()
        if path_list_has(value, folder) or path_list_has(self.registry.read_machine_path(), folder):
            return None
        if not value.strip():
            value = str(folder)
        elif value.endswith(";"):
            value += str(folder)
        else:
            value += ";" + str(folder)
        self.registry.write_user_path(value, kind)
        self.notify()
        return "registry"

    def remove(self, folder, where=None):
        value, kind = self.registry.read_user_path()
        entries = value.split(";")
        kept = [entry for entry in entries if not same_folder(entry, folder)]
        if len(kept) == len(entries):
            return False
        self.registry.write_user_path(";".join(kept), kind)
        self.notify()
        return True

    def describe(self, where):
        return ""

    def new_terminal_path(self, folder):
        values = [self.registry.read_machine_path(), self.registry.read_user_path()[0]]
        entries = [expand(entry) for value in values for entry in value.split(";") if entry.strip()]
        return os.pathsep.join(entries)


class ShellUserPath:
    """PATH for new terminals on macOS and Linux: a marked line in the
    startup file of the user's shell."""

    def __init__(self, home=None, shell=None, system=None, environ=None):
        self.environ = os.environ if environ is None else environ
        self.home = Path(home) if home else Path.home()
        self.shell = self.environ.get("SHELL", "") if shell is None else shell
        self.system = system or platform.system()

    def startup_file(self):
        name = os.path.basename(self.shell)
        if name == "zsh":
            return Path(self.environ.get("ZDOTDIR") or str(self.home)) / ".zshrc"
        if name == "bash" and self.system != "Darwin":
            return self.home / ".bashrc"
        if name == "bash":
            # macOS terminals start login shells, which read only the first of
            # these: a new .bash_profile would hide an existing .profile.
            for rc in (".bash_profile", ".bash_login", ".profile"):
                if (self.home / rc).is_file():
                    return self.home / rc
            return self.home / ".bash_profile"
        if name == "fish":
            config = self.environ.get("XDG_CONFIG_HOME") or str(self.home / ".config")
            return Path(config) / "fish" / "conf.d" / "hivemind.fish"
        return self.home / ".profile"

    def add(self, folder):
        """Add the line; returns the file for the uninstaller, or None."""
        if on_path(self.environ.get("PATH", ""), folder):
            return None
        rc = self.startup_file()
        text = rc.read_text(encoding="utf-8", errors="surrogateescape") if rc.is_file() else ""
        if BLOCK_START in text:
            return None  # an earlier run added it
        if rc.suffix == ".fish":
            inner = escaped(folder, '\\"$')
            body = f'contains -- "{inner}" $PATH; or set -gx PATH "{inner}" $PATH\n'
        else:
            inner = escaped(folder, '\\"$`')
            body = f'case ":$PATH:" in *":{inner}:"*) ;; *) export PATH="{inner}:$PATH" ;; esac\n'
        rc.parent.mkdir(parents=True, exist_ok=True)
        with rc.open("a", encoding="utf-8") as handle:
            if text and not text.endswith("\n"):
                handle.write("\n")
            handle.write(f"\n{BLOCK_START}\n{body}{BLOCK_END}\n")
        return str(rc)

    def remove(self, folder, where=None):
        if not where:
            return False
        rc = Path(where)
        try:
            text = rc.read_text(encoding="utf-8", errors="surrogateescape")
        except OSError:
            return False
        if BLOCK_START not in text:
            return False
        if rc.name == "hivemind.fish":
            rc.unlink()  # a file of our own
            return True
        kept, skipping = [], False
        for line in text.splitlines(True):
            bare = line.rstrip("\r\n")
            if bare == BLOCK_START:
                skipping = True
                if kept and not kept[-1].strip():
                    kept.pop()  # the blank line add() put before the block
            elif bare == BLOCK_END:
                skipping = False
            elif not skipping:
                kept.append(line)
        # Bytes that aren't UTF-8 go back as they were; a symlinked rc stays one.
        rc.write_text("".join(kept), encoding="utf-8", errors="surrogateescape")
        return True

    def describe(self, where):
        return f" (in {where})"

    def new_terminal_path(self, folder):
        current = self.environ.get("PATH", "")
        rc = self.startup_file()
        try:
            ours = BLOCK_START in rc.read_text(encoding="utf-8", errors="surrogateescape")
        except OSError:
            ours = False
        return str(folder) + os.pathsep + current if ours else current


def default_user_path():
    return WindowsUserPath() if WINDOWS else ShellUserPath()


def write_marker(layout, where):
    layout.prefix.mkdir(parents=True, exist_ok=True)
    data = {"folder": str(layout.bin_dir), "where": where}
    layout.marker.write_text(json.dumps(data), encoding="utf-8")


def read_marker(layout):
    try:
        data = json.loads(layout.marker.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


# ---------------------------------------------------------------- programs

class Result:
    def __init__(self, code, output):
        self.code = code
        self.output = output


def run(command, env=None, timeout=None):
    """Run a program quietly; its output comes back for when it fails."""
    try:
        proc = subprocess.run(
            [str(part) for part in command], stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
            env=env or child_env(), timeout=timeout, check=False)
    except (OSError, subprocess.SubprocessError) as exc:
        return Result(1, str(exc))
    return Result(proc.returncode, proc.stdout.decode("utf-8", "replace"))


def run_attached(command, env=None):
    """Run a program in this window, so it can ask its questions."""
    try:
        command = [str(part) for part in command]
        return subprocess.run(command, env=env or child_env(), check=False).returncode
    except OSError:
        return 1


def tail(output, lines=12):
    kept = [line for line in output.splitlines() if line.strip()]
    return "\n".join(kept[-lines:])


def pip_failure(result, log):
    advice = []
    if NETWORK_TROUBLE.search(result.output) or MISSING_PARTS.search(result.output):
        advice += ["HiveMind could not download the parts it needs.",
                   "Check your internet connection or VPN, then run this again,",
                   "or install from a folder of wheels: --from FOLDER"]
    elif FILE_IN_USE.search(result.output):
        advice += ["A HiveMind file is in use.", IN_USE]
    advice.append(f"Full details: {log}")
    return Stop("Installing HiveMind failed.", *advice, details=tail(result.output))


def setup_support(hm, env=None):
    """'none', 'setup' or 'remove': what this install's hm setup offers. The
    probe gets a throwaway HIVEMIND_HOME, so it can't use up the one-time
    "HiveMind upgraded" notice."""
    probe_home = tempfile.mkdtemp(prefix="hivemind-probe-")
    try:
        probe_env = dict(env or child_env())
        probe_env["HIVEMIND_HOME"] = probe_home
        result = run([hm, "setup", "--help"], env=probe_env, timeout=120)
    finally:
        shutil.rmtree(probe_home, ignore_errors=True)
    if result.code != 0:
        return "none"
    return "remove" if "--remove" in result.output else "setup"


# --------------------------------------------------------------- installer

class Installer:
    def __init__(self, options, out=None, user_path=None):
        self.options = options
        self.out = out or Output()
        self.user_path = user_path if user_path is not None else default_user_path()
        self.layout = Layout(full_path(options.prefix or default_prefix()),
                             full_path(options.bin_dir or default_bin_dir()))
        self.env = child_env()

    # -- shared -----------------------------------------------------------

    def check_account(self):
        if WINDOWS:
            try:
                import ctypes
                if ctypes.windll.shell32.IsUserAnAdmin():
                    self.out.warn('You don\'t need "Run as administrator". HiveMind '
                                  "installs for the account running this window.")
            except Exception:  # noqa: BLE001, S110 - only a hint
                pass
        elif hasattr(os, "geteuid") and os.geteuid() == 0:
            if os.environ.get("SUDO_USER"):
                raise Stop("Run this without sudo: HiveMind installs for your own account.")
            self.out.warn("You are root, so HiveMind installs for root.")

    def venv_works(self):
        if not self.layout.python.exists():
            return False
        info = probe_python([str(self.layout.python)])
        return bool(info and info.version >= MIN_PYTHON)

    def base_python(self):
        """The Python to build HiveMind's environment from."""
        if self.options.python:
            info = probe_python([self.options.python])
            if not info:
                raise Stop(f"Can't run the Python you named: {self.options.python}")
            if info.from_store:
                raise store_python_stop()
            if not info.usable:
                raise Stop("HiveMind needs Python 3.10 or later. "
                           f"{self.options.python} is Python {info.label}.", *python_help())
            return info
        return current_python()

    # -- install ------------------------------------------------------------

    def install(self):
        out = self.out
        out.title("HiveMind installer")
        self.check_account()
        source = find_source(self.options.source)
        assert_not_busy(self.layout)
        self.ensure_venv()
        self.install_package(source)
        self.place_hm()
        new_terminal = self.update_path()
        setup_ok = self.run_setup()
        out.line()
        if new_terminal:
            out.line("Open a new terminal window first, so it finds the hm command.")
        if not setup_ok:
            out.warn("HiveMind is installed, but hm setup did not finish. Run: hm setup")
            return 1
        out.good(DONE)
        return 0

    def ensure_venv(self):
        layout, out = self.layout, self.out
        if layout.venv.exists():
            if not looks_like_venv(layout.venv):
                raise Stop(f"{layout.venv} is in the way: it is not a HiveMind environment.",
                           "Move it somewhere else, or choose another folder with --prefix.")
            if self.venv_works():
                out.step(f"Updating HiveMind in {layout.prefix}")
                return
            out.step("Rebuilding HiveMind's environment (the old one stopped working).")
            remove_path(layout.venv)
        python = self.base_python()
        out.step(f"Using Python {python.label}: {python.executable}")
        out.step(f"Creating HiveMind's own environment in {layout.prefix}")
        made_prefix = not layout.prefix.exists()
        layout.prefix.mkdir(parents=True, exist_ok=True)
        result = run([python.executable, "-m", "venv", layout.venv], self.env)
        if result.code == 0 and layout.python.exists():
            return
        if layout.venv.exists():
            shutil.rmtree(str(layout.venv), ignore_errors=True)
        if made_prefix:
            remove_if_empty(layout.prefix)
        if "ensurepip" in result.output:
            raise Stop("Python's venv module is missing.",
                       "On Ubuntu or Debian, install it with: sudo apt install python3-venv",
                       "Then run this installer again.", details=tail(result.output))
        raise Stop("Could not create HiveMind's Python environment.",
                   f"Check that you can write to {layout.prefix}, then run this again.",
                   details=tail(result.output))

    def install_package(self, source):
        layout, out = self.layout, self.out
        out.step("Installing HiveMind. This can take a minute...")
        if layout.log.exists():
            layout.log.unlink()
        pip = [layout.python, "-m", "pip", "--disable-pip-version-check", "--no-input",
               "--log", layout.log]
        build = tempfile.mkdtemp(prefix="hivemind-wheel-")
        try:
            if source.kind == "source":
                result = run(pip + ["wheel", "--quiet", "--no-deps", "--wheel-dir", build,
                                    source.path], self.env)
                if result.code != 0:
                    raise pip_failure(result, layout.log)
                built = sorted(Path(build).glob(WHEEL_GLOB))
                if not built:
                    raise Stop("Building HiveMind produced no package.",
                               f"Full details: {layout.log}")
                wanted, links = str(built[0]), build
            elif source.kind == "wheel":
                wanted, links = str(source.path), str(source.path.parent)
            else:
                wanted, links = PACKAGE, str(source.path)
            # Offline first: wheels next to HiveMind's, or already installed,
            # may be all it needs. The internet only fills in what's missing.
            install = pip + ["install", "--quiet", "--upgrade", "--find-links", links]
            result = run(install + ["--no-index", wanted], self.env)
            if result.code != 0 and MISSING_PARTS.search(result.output):
                out.step("Getting the rest of what HiveMind needs from the internet...")
                result = run(install + [wanted], self.env)
            if result.code != 0:
                raise pip_failure(result, layout.log)
            # Replace HiveMind itself even when its version number is unchanged.
            result = run(pip + ["install", "--quiet", "--no-index", "--no-deps",
                                "--force-reinstall", "--find-links", links, wanted], self.env)
            if result.code != 0:
                raise pip_failure(result, layout.log)
        finally:
            shutil.rmtree(build, ignore_errors=True)
        ask = f"from importlib.metadata import version; print(version('{PACKAGE}'))"
        result = run([layout.python, "-c", ask], self.env)
        version = result.output.strip().splitlines()[-1:] if result.code == 0 else []
        out.step(f"Installed HiveMind {version[0]}." if version else "Installed HiveMind.")

    def place_hm(self):
        layout = self.layout
        if not layout.hm.exists():
            raise Stop(f"The hm command is missing from {layout.venv}.",
                       "Run this installer again.")
        if (layout.hm_copy.exists() or layout.hm_copy.is_symlink()) and not owns_hm_copy(layout):
            self.out.warn(f"Replacing the hm that was already in {layout.bin_dir}.")
        try:
            layout.bin_dir.mkdir(parents=True, exist_ok=True)
            if WINDOWS:
                # pip's hm.exe carries the full path of the environment's
                # Python, so a copy of it works from any folder.
                shutil.copy2(str(layout.hm), str(layout.hm_copy))
            else:
                if layout.hm_copy.is_symlink() or layout.hm_copy.exists():
                    layout.hm_copy.unlink()
                layout.hm_copy.symlink_to(layout.hm)
        except OSError:
            raise Stop(f"Could not write {layout.hm_copy}.", IN_USE)
        self.out.step(f"The hm command is in {layout.bin_dir}")

    def update_path(self):
        """Put the bin folder on the user's PATH. True when this terminal
        started before that and a new one is needed."""
        layout, out = self.layout, self.out
        if self.options.no_path:
            out.step(f"Left your PATH alone (--no-path). Run hm as {layout.hm_copy}")
            return False
        try:
            where = self.user_path.add(layout.bin_dir)
            if where:
                write_marker(layout, where)
                out.step(f"Added {layout.bin_dir} to your PATH{self.user_path.describe(where)}.")
            first = shutil.which("hm", path=self.user_path.new_terminal_path(layout.bin_dir))
        except (OSError, ValueError):
            out.warn(f"Could not add {layout.bin_dir} to your PATH. Run hm as {layout.hm_copy}")
            return False
        if first and not same_place(first, layout.hm_copy):
            out.warn(f"Another hm comes first on your PATH: {first}")
            out.warn("Remove that one, or HiveMind's hm won't be the one that runs.")
        current = self.env.get("PATH", "")
        if on_path(current, layout.bin_dir):
            return False
        # hm setup runs from here, and should find hm where new terminals will.
        self.env["PATH"] = os.pathsep.join([p for p in (current, str(layout.bin_dir)) if p])
        return True

    def run_setup(self):
        """True unless hm setup ran and failed."""
        out = self.out
        if self.options.skip_setup:
            out.step("Skipped hm setup (--skip-setup).")
            return True
        if setup_support(self.layout.hm, self.env) == "none":
            out.step("Skipped connecting your AI tools: this HiveMind has no hm setup yet.")
            return True
        out.step("Connecting HiveMind to your AI tools (hm setup)...")
        out.line()
        if run_attached([self.layout.hm, "setup"], self.env) != 0:
            out.warn("hm setup did not finish. Run it again later: hm setup")
            return False
        return True

    # -- uninstall ----------------------------------------------------------

    def uninstall(self):
        layout, out = self.layout, self.out
        out.title("HiveMind uninstaller")
        self.check_account()
        has_venv = layout.venv.is_dir() and looks_like_venv(layout.venv)
        has_copy = owns_hm_copy(layout)
        if not has_venv and not has_copy:
            out.step(f"HiveMind is not installed in {layout.prefix}. Nothing to remove.")
            return 0
        assert_not_busy(layout)
        if self.options.skip_setup:
            out.step("Skipped hm setup --remove (--skip-setup).")
        elif (has_venv and layout.hm.exists() and self.venv_works()
              and setup_support(layout.hm, self.env) == "remove"):
            out.step("Disconnecting HiveMind from your AI tools (hm setup --remove)...")
            if run_attached([layout.hm, "setup", "--remove"], self.env) != 0:
                out.warn("hm setup --remove did not finish; removing HiveMind anyway.")
        marker = read_marker(layout)
        if has_copy:
            remove_path(layout.hm_copy)
            out.step(f"Removed {layout.hm_copy}")
        if has_venv:
            remove_path(layout.venv)
        for leftover in (layout.log, layout.marker):
            if leftover.exists():
                leftover.unlink()
        remove_if_empty(layout.prefix)
        out.step(f"Removed HiveMind from {layout.prefix}")
        ours = marker and same_place(marker.get("folder", ""), layout.bin_dir)
        if ours and not self.options.no_path:
            self.undo_path(marker.get("where"))
        out.step("Your project memory stays in each project's .hivemind folder.")
        out.good("Done. HiveMind is uninstalled.")
        return 0

    def undo_path(self, where):
        """Take the bin folder off PATH, if nothing else lives there now."""
        folder = self.layout.bin_dir
        if folder.is_dir() and any(folder.iterdir()):
            return
        try:
            if self.user_path.remove(folder, where):
                self.out.step(f"Removed {folder} from your PATH.")
        except (OSError, ValueError):
            self.out.warn(f"Could not take {folder} off your PATH.")
        if WINDOWS:
            remove_if_empty(folder)


# -------------------------------------------------------------------- main

def parse_args(argv):
    parser = argparse.ArgumentParser(
        prog="install.py",
        description="Install HiveMind for this user, or remove it again.")
    parser.add_argument(
        "--from", dest="source", metavar="PATH",
        help="install from a HiveMind .whl file, a folder of wheels (works "
             "offline when it holds everything), or a HiveMind source folder")
    parser.add_argument(
        "--prefix", metavar="DIR",
        help=f"where HiveMind lives (default: {default_prefix()}); its Python environment "
             "goes in the venv folder inside")
    parser.add_argument(
        "--bin-dir", metavar="DIR",
        help=f"where the hm command goes (default: {default_bin_dir()})")
    parser.add_argument(
        "--python", metavar="EXE",
        help="the Python (3.10 or later) to build HiveMind's environment from")
    parser.add_argument("--skip-setup", action="store_true", help='don\'t run "hm setup"')
    parser.add_argument("--no-path", action="store_true",
                        help="don't add the bin folder to your PATH")
    parser.add_argument(
        "--uninstall", action="store_true",
        help='remove HiveMind: runs "hm setup --remove", then deletes its '
             "environment and the hm command; project memory is kept")
    return parser.parse_args(argv)


def main(argv=None, out=None, user_path=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if tuple(sys.version_info[:2]) < MIN_PYTHON:
        return relaunch(argv, out=out)
    options = parse_args(argv)
    out = out or Output()
    installer = None
    try:
        if current_python().from_store:
            raise store_python_stop()
        installer = Installer(options, out, user_path)
        return installer.uninstall() if options.uninstall else installer.install()
    except Stop as stop:
        if stop.details:
            out.line()
            for line in stop.details.splitlines():
                out.detail(line)
        out.line()
        out.bad(stop.message)
        for line in stop.advice:
            out.step(line)
        return 1
    except KeyboardInterrupt:
        out.line()
        out.bad("Stopped.")
        return 1
    except Exception as exc:  # noqa: BLE001 - one plain line, the rest to the log
        out.line()
        out.bad(f"HiveMind setup stopped: {exc}")
        log = installer.layout.log if installer else None
        if log is not None and log.parent.is_dir():
            try:
                with log.open("a", encoding="utf-8") as handle:
                    handle.write(traceback.format_exc())
                out.step(f"Details: {log}")
            except OSError:
                pass
        return 1


if __name__ == "__main__":
    sys.exit(main())
