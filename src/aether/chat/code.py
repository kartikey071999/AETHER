"""Read the files FORGE reported writing, for display only.

Only paths FORGE named are considered, and only when they stay inside that task's workspace
directory under the configured workspace root: no ``..``, no symlinks, regular text files only.
Reads are bounded (file count and bytes per file); nothing is ever written.

A directory on the path may be swapped for a link between the containment check and the open,
so the check is repeated on what was actually opened: on POSIX the file is opened one component
at a time relative to its parent's descriptor with ``O_NOFOLLOW``; on Windows, which has no
``O_NOFOLLOW``, every component is refused if it is a reparse point (symlink or junction) and the
opened handle's final path (``GetFinalPathNameByHandleW``) must be exactly the checked path.
Anything that cannot be verified is not shown.
"""

import codecs
import errno
import ntpath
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
        _load(base, target, entry)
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
            if current.is_symlink() or _is_reparse_point(current):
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


def _race_point(stage: str, path: Path) -> None:
    """Test hook between the containment check and the open; does nothing in production."""


def _load(base: Path, path: Path, entry: dict[str, Any]) -> None:
    _race_point("load", path)
    before = os.lstat(path)
    if not stat.S_ISREG(before.st_mode):
        raise Refused(_LINKED if stat.S_ISLNK(before.st_mode) else _NOT_FILE)
    if getattr(before, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0):
        raise Refused(_LINKED)
    fd = _open_windows(base, path) if os.name == "nt" else _open_posix(base, path)
    with os.fdopen(fd, "rb") as handle:
        info = os.fstat(handle.fileno())
        # The path may have been swapped (e.g. for a link out of the workspace) after it was
        # checked; only read the very file that was checked.
        if (info.st_dev, info.st_ino) != (before.st_dev, before.st_ino):
            raise Refused(_CHANGED)
        if not stat.S_ISREG(info.st_mode):
            raise Refused(_NOT_FILE)
        if info.st_nlink > 1:
            raise Refused(_LINKED)
        if os.name == "nt":
            _check_windows(base, path, handle.fileno())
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


def _open_posix(base: Path, path: Path) -> int:
    """Open ``path`` one component at a time from ``base``, never following a link."""
    nofollow = getattr(os, "O_NOFOLLOW", 0)
    directory = getattr(os, "O_DIRECTORY", 0)
    if not (nofollow and directory and os.open in os.supports_dir_fd):
        raise Refused(_UNREADABLE)
    common = os.O_RDONLY | nofollow | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NOCTTY", 0)
    parts = path.relative_to(base).parts
    try:
        current = os.open(base, common | directory)
        try:
            for part in parts[:-1]:
                parent, current = current, -1
                try:
                    current = os.open(part, common | directory, dir_fd=parent)
                finally:
                    os.close(parent)
            return os.open(parts[-1], common | getattr(os, "O_NONBLOCK", 0), dir_fd=current)
        finally:
            if current >= 0:
                os.close(current)
    except OSError as error:
        if error.errno in (errno.ELOOP, errno.EMLINK, errno.ENOTDIR):
            raise Refused(_LINKED) from None
        if error.errno == errno.ENOENT:
            raise Refused(_CHANGED) from None
        raise


def _open_windows(base: Path, path: Path) -> int:
    _refuse_reparse_points(base, path)
    _race_point("open", path)
    return os.open(path, os.O_RDONLY | getattr(os, "O_BINARY", 0))


def _refuse_reparse_points(base: Path, path: Path) -> None:
    """Refuse when the workspace or any directory below it is a symlink or junction.

    The file itself was already checked with ``lstat`` and is compared with the opened handle.
    """
    current = base
    for part in ("", *path.relative_to(base).parts[:-1]):
        current = current / part if part else current
        if _is_reparse_point(current):
            raise Refused(_LINKED)


def _is_reparse_point(path: Path) -> bool:
    try:
        attributes = getattr(os.stat(path, follow_symlinks=False), "st_file_attributes", 0)
    except FileNotFoundError:
        return False
    return bool(attributes & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0))


def _check_windows(base: Path, path: Path, fd: int) -> None:
    """The opened handle must really be ``path``: no component was followed elsewhere."""
    try:
        final = _final_path(fd)
    except OSError:
        raise Refused(_UNREADABLE) from None
    if ntpath.normcase(final) != ntpath.normcase(str(path)):
        raise Refused(_OUTSIDE)
    _refuse_reparse_points(base, path)


def _final_path(fd: int) -> str:
    """The real location of the file behind ``fd`` (Windows), without the long-path prefix."""
    import ctypes
    import msvcrt
    from ctypes import wintypes

    function = ctypes.WinDLL("kernel32", use_last_error=True).GetFinalPathNameByHandleW
    function.argtypes = [wintypes.HANDLE, wintypes.LPWSTR, wintypes.DWORD, wintypes.DWORD]
    function.restype = wintypes.DWORD
    handle = msvcrt.get_osfhandle(fd)
    size = 512
    while True:
        buffer = ctypes.create_unicode_buffer(size)
        length = function(handle, buffer, size, 0)
        if length == 0:
            raise ctypes.WinError(ctypes.get_last_error())
        if length < size:
            break
        size = length + 1
    final = buffer.value
    if final.startswith("\\\\?\\UNC\\"):
        return "\\\\" + final[8:]
    if final.startswith("\\\\?\\"):
        return final[4:]
    return final
