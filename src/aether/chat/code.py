"""Read the files FORGE reported writing, for display only.

Only paths FORGE named are considered, and only when they stay inside that task's workspace
directory under the configured workspace root: no ``..``, no symlinks, regular text files only.
Reads are bounded (file count and bytes per file); nothing is ever written.
"""

import codecs
import os
import stat
from collections.abc import Sequence
from pathlib import Path, PurePosixPath
from typing import Any
from uuid import UUID

MAX_FILES = 10
MAX_FILE_BYTES = 64 * 1024
MAX_NAME_CHARS = 200
_OUTSIDE = "not shown: outside the task workspace"
_MISSING = "not shown: the file is no longer in the workspace"
_NOT_FILE = "not shown: not a regular file"
_LINKED = "not shown: linked file"
_BINARY = "not shown: binary file"
_UNREADABLE = "not shown: the file could not be read"
_CHANGED = "not shown: the file changed while it was being read"


class Refused(Exception):
    """A reported path that must not be read; the message is safe to show."""


def workspace_id(*candidates: object) -> UUID | None:
    """The first candidate that is a task id; the workspace directory is named after it."""
    for value in candidates:
        try:
            return value if isinstance(value, UUID) else UUID(str(value))
        except ValueError:
            continue
    return None


def read_reported_files(
    workspace_root: Path, workspace: UUID, reported: Sequence[object]
) -> dict[str, Any]:
    """Display data for up to ``MAX_FILES`` reported files; ``omitted`` counts the rest."""
    names = list(dict.fromkeys(item for item in reported if isinstance(item, str) and item))
    base: Path | None
    try:
        base = (workspace_root / str(workspace)).resolve(strict=True)
        # A workspace directory that is a link out of the root is not trusted.
        if base.parent != workspace_root.resolve(strict=True):
            base = None
    except OSError:
        base = None
    files = [_read_one(base, name) for name in names[:MAX_FILES]]
    return {"files": files, "omitted": max(0, len(names) - MAX_FILES)}


def _read_one(base: Path | None, name: str) -> dict[str, Any]:
    entry: dict[str, Any] = {
        "path": PurePosixPath(name.replace("\\", "/")).name[:MAX_NAME_CHARS] or "(file)",
        "size": None,
        "content": None,
        "truncated": False,
        "note": None,
    }
    try:
        if base is None:
            raise Refused(_MISSING)
        target = _locate(base, name)
        entry["path"] = target.relative_to(base).as_posix()[:MAX_NAME_CHARS]
        _load(target, entry)
    except Refused as refusal:
        entry["note"] = str(refusal)
    except OSError:
        entry["note"] = _UNREADABLE
    return entry


def _locate(base: Path, name: str) -> Path:
    """The file inside ``base`` that ``name`` points at, or ``Refused``."""
    if "\x00" in name:
        raise Refused(_OUTSIDE)
    raw = Path(name)
    rooted = bool(raw.anchor)
    if ".." in raw.parts or (rooted and not _is_inside(raw, base)):
        raise Refused(_OUTSIDE)
    # Relative paths are workspace-relative; FORGE also records the resolved absolute path.
    candidates = [raw] if rooted else [base.parent / raw, base / raw]
    for candidate in candidates:
        if not _is_inside(candidate, base):
            continue
        lexical = Path(os.path.abspath(candidate))
        current = base
        for part in lexical.relative_to(base).parts:
            current = current / part
            if current.is_symlink():
                raise Refused(_OUTSIDE)
        if not current.exists():
            continue
        resolved = current.resolve(strict=True)
        if not _is_inside(resolved, base):
            raise Refused(_OUTSIDE)
        return resolved
    raise Refused(_MISSING)


def _is_inside(path: Path, base: Path) -> bool:
    try:
        Path(os.path.abspath(path)).relative_to(base)
    except ValueError:
        return False
    return Path(os.path.abspath(path)) != base


def _load(path: Path, entry: dict[str, Any]) -> None:
    before = os.lstat(path)
    if not stat.S_ISREG(before.st_mode):
        raise Refused(_LINKED if stat.S_ISLNK(before.st_mode) else _NOT_FILE)
    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
    with os.fdopen(os.open(path, flags), "rb") as handle:
        info = os.fstat(handle.fileno())
        # The path may have been swapped (e.g. for a link out of the workspace) after it was
        # checked; only read the very file that was checked.
        if (info.st_dev, info.st_ino) != (before.st_dev, before.st_ino):
            raise Refused(_CHANGED)
        if not stat.S_ISREG(info.st_mode):
            raise Refused(_NOT_FILE)
        if info.st_nlink > 1:
            raise Refused(_LINKED)
        entry["size"] = info.st_size
        data = handle.read(MAX_FILE_BYTES)
    truncated = info.st_size > len(data)
    if b"\x00" in data:
        raise Refused(_BINARY)
    try:
        text = codecs.getincrementaldecoder("utf-8")().decode(data, final=not truncated)
    except UnicodeDecodeError:
        raise Refused(_BINARY) from None
    entry["content"] = text
    entry["truncated"] = truncated
