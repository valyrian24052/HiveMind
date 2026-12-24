"""hm wrap copies its context to the clipboard on macOS and Linux.

subprocess.Popen takes no timeout (communicate does): passing one raised
TypeError, so the copy crashed on both. Windows takes the file fallback.
"""
from __future__ import annotations

import subprocess
import sys

import pytest

from hivemind.commands import wrap


class FakePopen:
    calls: list = []

    def __init__(self, args, **kwargs):
        FakePopen.calls.append(("init", args, kwargs))

    def communicate(self, data=None, timeout=None):
        FakePopen.calls.append(("communicate", data, timeout))
        return (b"", b"")


@pytest.mark.parametrize("platform, command", [("darwin", "pbcopy"), ("linux", "xclip")])
def test_the_clipboard_copy_passes_its_timeout_to_communicate(monkeypatch, capsys, platform, command):
    FakePopen.calls = []
    monkeypatch.setattr(sys, "platform", platform)
    monkeypatch.setattr(subprocess, "Popen", FakePopen)

    wrap._inject_clipboard("# context", 12)

    (start, args, kwargs), (step, data, timeout) = FakePopen.calls
    assert args[0] == command and "timeout" not in kwargs
    assert step == "communicate" and data == b"# context" and timeout == 5
    assert "copied to clipboard" in capsys.readouterr().out
