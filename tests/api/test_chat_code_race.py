"""A directory on the path swapped for a link after the containment check is never followed."""

import os
from pathlib import Path
from uuid import uuid4

import pytest

from aether.chat import code
from aether.chat.code import read_reported_files

SECRET = "TOP-SECRET-VALUE"
REFUSED = {code._LINKED, code._OUTSIDE, code._CHANGED}


def _link_dir(target: Path, link: Path) -> None:
    if os.name == "nt":
        import _winapi

        _winapi.CreateJunction(str(target), str(link))
    else:
        os.symlink(target, link, target_is_directory=True)


def _layout(tmp_path: Path) -> tuple[Path, object, Path]:
    root = tmp_path / "root"
    task = uuid4()
    (root / str(task) / "a" / "b").mkdir(parents=True)
    (root / str(task) / "a" / "b" / "f.txt").write_text("inside")
    outside = tmp_path / "outside"
    (outside / "a" / "b").mkdir(parents=True)
    (outside / "a" / "b" / "f.txt").write_text(SECRET)
    return root, task, outside


def _swap_at(monkeypatch, wanted_stage: str, original: Path, target: Path) -> list[bool]:
    swapped: list[bool] = []

    def hook(stage: str, path: Path) -> None:
        if stage == wanted_stage and not swapped:
            try:
                original.rename(original.with_name(original.name + ".old"))
                _link_dir(target, original)
            except OSError:
                pytest.skip("directory links cannot be created here")
            swapped.append(True)

    monkeypatch.setattr(code, "_race_point", hook)
    return swapped


@pytest.mark.parametrize("depth", ["a", "a/b"])
def test_ancestor_swapped_after_the_check_is_not_followed(tmp_path, monkeypatch, depth) -> None:
    root, task, outside = _layout(tmp_path)
    swapped = _swap_at(monkeypatch, "load", root / str(task) / depth, outside / depth)

    [entry] = read_reported_files(root, task, ["a/b/f.txt"])["files"]

    assert swapped
    assert entry["content"] is None and entry["note"] in REFUSED
    assert (root / str(task) / "a" / "b" / "f.txt").read_text() == SECRET


@pytest.mark.skipif(os.name != "nt", reason="the pre-open reparse check is Windows-only")
def test_ancestor_swapped_between_the_reparse_check_and_the_open(tmp_path, monkeypatch) -> None:
    root, task, outside = _layout(tmp_path)
    swapped = _swap_at(monkeypatch, "open", root / str(task) / "a", outside / "a")

    [entry] = read_reported_files(root, task, ["a/b/f.txt"])["files"]

    assert swapped
    assert entry["content"] is None and entry["note"] in REFUSED


def test_handle_whose_final_path_is_elsewhere_is_refused(tmp_path, monkeypatch) -> None:
    root, task, _ = _layout(tmp_path)
    monkeypatch.setattr(code.os, "name", "nt")
    monkeypatch.setattr(code, "_open_windows", lambda base, path: os.open(path, os.O_RDONLY))
    monkeypatch.setattr(code, "_refuse_reparse_points", lambda base, path: None)
    monkeypatch.setattr(code, "_final_path", lambda fd: str(tmp_path / "outside" / "f.txt"))

    [entry] = read_reported_files(root, task, ["a/b/f.txt"])["files"]

    assert entry["content"] is None and entry["note"] == code._OUTSIDE


def test_junction_or_symlink_inside_the_workspace_is_refused(tmp_path) -> None:
    root, task, _ = _layout(tmp_path)
    workspace = root / str(task)
    try:
        _link_dir(workspace / "a", workspace / "c")
    except OSError:
        pytest.skip("directory links cannot be created here")

    [entry] = read_reported_files(root, task, ["c/b/f.txt"])["files"]

    assert entry["content"] is None and entry["note"] in REFUSED


def test_nested_file_is_still_read(tmp_path) -> None:
    root, task, _ = _layout(tmp_path)

    [entry] = read_reported_files(root, task, ["a/b/f.txt"])["files"]

    assert entry["content"] == "inside" and entry["note"] is None
