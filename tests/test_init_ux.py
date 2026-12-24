"""Tests for the v0.1.3 init UX additions.

`_detect_main_folders` (the purpose seeder's folder fallback) lists the
project's real top-level folders. The L-048 stack pre-fill of PROJECT_MAP.md
is gone: purpose.md and the code map replaced that file.

L-049: `_print_mcp_config` — emits a copy-pasteable JSON block plus the
client-config file paths. Pure-print, but we still pin the format so
regressions are loud.
"""
from __future__ import annotations
import json

from pathlib import Path

import pytest

from conftest import set_fake_home
from hivemind.commands import init as init_module
from hivemind.commands.init import (
    _detect_main_folders,
    _print_mcp_config,
)


# ── _detect_main_folders ────────────────────────────────────────────────


def test_detect_main_folders(tmp_path: Path) -> None:
    for d in ("src", "tests", "docs"):
        (tmp_path / d).mkdir()
    (tmp_path / "node_modules").mkdir()  # should NOT be reported

    found = dict(_detect_main_folders(tmp_path))
    assert "src" in found
    assert "tests" in found
    assert "docs" in found
    assert "node_modules" not in found


# ── _print_mcp_config ───────────────────────────────────────────────────


def test_print_mcp_config_contains_expected_pieces(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Default since 0.3.0: one server for every registered project, so the
    # printed config carries no --root. HOME is redirected because the function
    # also scans real client configs, and a test must not read the developer's.
    set_fake_home(monkeypatch, str(tmp_path / "fake-home"))
    _print_mcp_config(tmp_path / "myproj")
    out = capsys.readouterr().out
    assert '"mcpServers"' in out
    assert '"hivemind"' in out
    assert '"-m", "hivemind.mcp_server"' in out
    assert '"--root"' not in out  # not in the JSON block
    # HiveMind: no machine-wide default project; a session binds by name
    assert "hm project use" not in out
    assert 'project="myproj"' in out
    # All 4 client paths should be mentioned.
    assert "Claude Desktop" in out
    assert "Cursor" in out
    assert "Antigravity" in out
    assert "Codex" in out
    assert "config.toml" in out  # Codex TOML note


def test_print_mcp_config_single_project_still_pins_the_root(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """`--mcp-config-single` keeps the pinned form for one-repo setups."""
    _print_mcp_config(tmp_path / "myproj", single_project=True)
    out = capsys.readouterr().out
    # The printed block is JSON, so the path is escaped the way json.dumps
    # escapes it. On Windows that means doubled backslashes — asserting the raw
    # path passes on POSIX and fails on Windows against correct output.
    escaped = json.dumps(str(tmp_path / "myproj"))[1:-1]
    assert f'--root", "{escaped}"' in out
    assert "this project only" in out


def test_print_mcp_config_uses_absolute_python(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    import sys
    _print_mcp_config(tmp_path)
    out = capsys.readouterr().out
    # Absolute path (sys.executable), not bare "python" — and JSON-escaped,
    # which is what makes this pass on Windows too.
    escaped = json.dumps(sys.executable)[1:-1]
    assert f'"command": "{escaped}"' in out


def test_init_warns_when_a_client_config_still_pins_one_repo(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """An upgrader's client still points at one repo — say so, don't edit it."""
    home = tmp_path / "home"
    (home / ".cursor").mkdir(parents=True)
    (home / ".cursor" / "mcp.json").write_text(
        '{"mcpServers":{"hivemind":{"args":["-m","hivemind.mcp_server",'
        '"--root","/old/repo"]}}}',
        encoding="utf-8",
    )
    set_fake_home(monkeypatch, str(home))

    _print_mcp_config(tmp_path / "myproj")
    out = capsys.readouterr().out

    assert "still pins HiveMind to one repo" in out
    assert "Cursor" in out
    assert str(home / ".cursor" / "mcp.json") in out
    # the file is reported, never modified
    assert "--root" in (home / ".cursor" / "mcp.json").read_text(encoding="utf-8")


def test_init_detects_a_pin_set_through_the_environment(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Claude Desktop configs pin with an env block, not an arg."""
    home = tmp_path / "home"
    cfg = home / "Library/Application Support/Claude"
    cfg.mkdir(parents=True)
    (cfg / "claude_desktop_config.json").write_text(
        '{"mcpServers":{"hivemind":{"command":"python","args":["-m",'
        '"hivemind.mcp_server"],"env":{"HIVEMIND_ROOT":"/old/repo"}}}}',
        encoding="utf-8",
    )
    set_fake_home(monkeypatch, str(home))

    _print_mcp_config(tmp_path / "myproj")
    out = capsys.readouterr().out

    assert "still pins HiveMind to one repo" in out
    assert "Claude Desktop" in out


def test_init_prints_the_codex_toml_form(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Codex reads TOML — printing only JSON left them to translate it."""
    set_fake_home(monkeypatch, str(tmp_path / "fake-home"))

    _print_mcp_config(tmp_path / "myproj")
    out = capsys.readouterr().out

    assert "[mcp_servers.hivemind]" in out
    assert 'args = ["-m", "hivemind.mcp_server"]' in out


def test_linux_client_paths_are_scanned_and_xdg_is_honoured(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Linux keeps client config under XDG, which is often moved off ~/.config."""
    home = tmp_path / "home"
    xdg = tmp_path / "elsewhere"
    (xdg / "Claude").mkdir(parents=True)
    (xdg / "Claude" / "claude_desktop_config.json").write_text(
        '{"mcpServers":{"hivemind":{"args":["-m","hivemind.mcp_server",'
        '"--root","/old/repo"]}}}',
        encoding="utf-8",
    )
    set_fake_home(monkeypatch, str(home))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(xdg))

    _print_mcp_config(tmp_path / "myproj")
    out = capsys.readouterr().out

    assert "still pins HiveMind to one repo" in out
    assert str(xdg / "Claude" / "claude_desktop_config.json") in out


def test_printed_locations_match_the_platform(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A Linux user should not be told to look in ~/Library."""
    set_fake_home(monkeypatch, str(tmp_path / "fake-home"))
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    monkeypatch.setattr(init_module.sys, "platform", "linux")

    _print_mcp_config(tmp_path / "myproj")
    out = capsys.readouterr().out

    assert "~/.config/Claude/claude_desktop_config.json" in out
    assert "Library/Application Support" not in out


def test_windows_locations_use_windows_conventions(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Don't hand a Windows user a mix of %APPDATA% and ~/ paths."""
    set_fake_home(monkeypatch, str(tmp_path / "fake-home"))
    monkeypatch.setattr(init_module.sys, "platform", "win32")

    _print_mcp_config(tmp_path / "myproj")
    out = capsys.readouterr().out

    assert r"%USERPROFILE%\.cursor\mcp.json" in out
    assert r"%USERPROFILE%\.codex\config.toml" in out
    assert "~/.cursor" not in out
