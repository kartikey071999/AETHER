"""The credential file ACL is set with Windows tools run by absolute path, failing closed."""

import os
import subprocess
from pathlib import Path

import pytest

import aether.settings_store as module
from aether.settings_store import CredentialStoreError, _restrict_windows

SID = "S-1-5-21-1000-2000-3000-1001"


@pytest.fixture
def calls(monkeypatch) -> list[list[str]]:
    seen: list[list[str]] = []

    def run(argv, **kwargs):
        seen.append(argv)
        return subprocess.CompletedProcess(argv, 0, stdout=f'"host\\user","{SID}"\r\n')

    monkeypatch.setattr(module.subprocess, "run", run)
    return seen


def _system_root(tmp_path, monkeypatch, tools=("whoami", "icacls")):
    system32 = tmp_path / "System32"
    system32.mkdir()
    for tool in tools:
        (system32 / f"{tool}.exe").write_bytes(b"")
    monkeypatch.setenv("SystemRoot", str(tmp_path))
    return system32


def test_tools_are_run_from_system32_by_absolute_path(tmp_path, monkeypatch, calls) -> None:
    system32 = _system_root(tmp_path, monkeypatch)
    target = tmp_path / "credentials.json"

    _restrict_windows(target)

    assert calls == [
        [os.path.join(system32, "whoami.exe"), "/user", "/fo", "csv", "/nh"],
        [
            os.path.join(system32, "icacls.exe"),
            str(target),
            "/inheritance:r",
            "/grant:r",
            f"*{SID}:(F)",
        ],
    ]


@pytest.mark.parametrize("system_root", [None, "", "relative\\Windows"])
def test_missing_or_relative_system_root_fails_closed(monkeypatch, calls, system_root) -> None:
    if system_root is None:
        monkeypatch.delenv("SystemRoot", raising=False)
    else:
        monkeypatch.setenv("SystemRoot", system_root)

    with pytest.raises(CredentialStoreError):
        _restrict_windows(Path("credentials.json"))
    assert calls == []


def test_missing_tool_fails_closed(tmp_path, monkeypatch, calls) -> None:
    _system_root(tmp_path, monkeypatch, tools=("whoami",))

    with pytest.raises(CredentialStoreError):
        _restrict_windows(tmp_path / "credentials.json")
    assert [argv[0] for argv in calls] == [str(tmp_path / "System32" / "whoami.exe")]
