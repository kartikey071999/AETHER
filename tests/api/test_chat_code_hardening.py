"""Hardening of the build chat code viewer: a swapped file and a foreign workspace show nothing."""

import os
from pathlib import Path
from uuid import uuid4

from aether.chat import code
from aether.chat.code import read_reported_files

SECRET = "TOP-SECRET-VALUE"


def test_file_swapped_after_the_check_is_not_read(tmp_path, monkeypatch) -> None:
    task = uuid4()
    workspace = tmp_path / str(task)
    workspace.mkdir()
    (workspace / "slug.py").write_text("VALUE = 1")
    swapped = tmp_path / "swapped.txt"
    swapped.write_text(SECRET)
    real_lstat = os.lstat

    def lstat_then_swap(path):
        result = real_lstat(path)
        if Path(path).name == "slug.py":
            os.replace(swapped, path)
        return result

    monkeypatch.setattr(code.os, "lstat", lstat_then_swap)
    [entry] = read_reported_files(tmp_path, task, ["slug.py"])["files"]

    assert entry["content"] is None and entry["note"] == code._CHANGED
    assert (workspace / "slug.py").read_text() == SECRET


def test_unswapped_file_is_still_read(tmp_path) -> None:
    task = uuid4()
    (tmp_path / str(task)).mkdir()
    (tmp_path / str(task) / "slug.py").write_text("VALUE = 1")

    [entry] = read_reported_files(tmp_path, task, ["slug.py"])["files"]

    assert entry["content"] == "VALUE = 1" and entry["note"] is None
