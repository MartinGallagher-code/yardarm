# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Martin J. Gallagher
"""A project's files, for the browser, the viewer and the editor.

Nothing here draws: :class:`dropbuild.views.FilesView` and
:class:`dropbuild.views.FileView` show what these functions read, and the
application saves what the editor gives back through :func:`save_text`.

Any file can be *looked at*: text as lines, anything else as a hex dump.
Text files can be *edited*, up to :data:`EDIT_BYTES`; a file that is not
UTF-8 text is refused for the built-in editor rather than mangled.  A save
keeps the file's line endings and permissions -- an executable script stays
executable -- and replaces the file whole, so a crash leaves the old one.
"""

from __future__ import annotations

import os
import stat
import threading
import time
from typing import List, NamedTuple, Optional, Tuple

#: How much of a file the viewer reads.
VIEW_BYTES = 2 * 1024 * 1024
#: How much of a binary file the viewer dumps.
HEX_BYTES = 64 * 1024
#: The largest file the built-in editor takes.
EDIT_BYTES = 1024 * 1024
#: How much of the start of a file decides whether it is text.
SNIFF_BYTES = 8192


class Entry(NamedTuple):
    """One name in a directory listing."""

    name: str
    path: str
    is_dir: bool
    size: int
    mtime: float
    is_link: bool


class FileText(NamedTuple):
    """A file as the viewer shows it."""

    lines: List[str]
    binary: bool
    size: int
    shown: int          # bytes read, at most VIEW_BYTES (or HEX_BYTES)
    error: str          # why it could not be read, or ""


class EditRefused(Exception):
    """The built-in editor will not take this file; the message says why."""


def list_dir(path: str) -> List[Entry]:
    """``path``'s entries: directories first, then files, each by name
    without regard to case.  Raises OSError when it cannot be read."""
    out: List[Entry] = []
    with os.scandir(path) as found:
        for item in found:
            try:
                is_dir = item.is_dir()
                try:
                    info = item.stat()
                except OSError:                  # a link to nothing
                    info = item.stat(follow_symlinks=False)
                size, mtime = info.st_size, info.st_mtime
            except OSError:
                is_dir, size, mtime = False, 0, 0.0
            out.append(Entry(item.name, item.path, is_dir, size, mtime,
                             item.is_symlink()))
    out.sort(key=lambda e: (not e.is_dir, e.name.lower(), e.name))
    return out


def within(root: str, path: str) -> bool:
    """Whether ``path`` is ``root`` or under it, by name."""
    root = os.path.abspath(root)
    path = os.path.abspath(path)
    return path == root or path.startswith(root.rstrip(os.sep) + os.sep)


def human_size(size: int) -> str:
    """A size in at most five characters: 999, 1.2K, 34M."""
    if size < 1000:
        return str(size)
    value = float(size)
    for unit in "KMGT":
        value /= 1024
        if value < 9.95:
            return f"{value:.1f}{unit}"
        if value < 1000:
            return f"{value:.0f}{unit}"
    return f"{value:.0f}P"


def is_binary(data: bytes) -> bool:
    """Whether ``data`` -- the start of a file -- is not UTF-8 text."""
    if b"\0" in data[:SNIFF_BYTES]:
        return True
    try:
        data[:SNIFF_BYTES].decode("utf-8")
    except UnicodeDecodeError as exc:
        # A character cut in half by the sniff's end is still text.
        return exc.start < min(len(data), SNIFF_BYTES) - 3
    return False


def hexdump(data: bytes, offset: int = 0) -> List[str]:
    """``data`` as rows of sixteen bytes: offset, hex, and printable text."""
    rows = []
    for start in range(0, len(data), 16):
        chunk = data[start:start + 16]
        hexes = " ".join(f"{b:02x}" for b in chunk[:8])
        if len(chunk) > 8:
            hexes += "  " + " ".join(f"{b:02x}" for b in chunk[8:])
        text = "".join(chr(b) if 32 <= b < 127 else "." for b in chunk)
        rows.append(f"{offset + start:08x}  {hexes:<49} {text}")
    return rows


def read_for_view(path: str) -> FileText:
    """The file as the viewer shows it: its lines, or its hex dump."""
    try:
        size = os.path.getsize(path)
        with open(path, "rb") as handle:
            data = handle.read(VIEW_BYTES)
    except OSError as exc:
        return FileText([], False, 0, 0, exc.strerror or str(exc))
    if is_binary(data):
        data = data[:HEX_BYTES]
        return FileText(hexdump(data), True, size, len(data), "")
    text = data.decode("utf-8", "replace")
    lines = text.replace("\r\n", "\n").split("\n")
    if lines and lines[-1] == "" and len(lines) > 1:
        lines.pop()                              # the last line's newline
    return FileText(lines, False, size, len(data), "")


def load_for_edit(path: str) -> Tuple[str, str]:
    """The file's text for the built-in editor, and its line ending.

    Raises :class:`EditRefused` for a file that is too big, not text, or
    cannot be read.  A file that does not exist yet is empty.
    """
    try:
        size = os.path.getsize(path)
    except FileNotFoundError:
        return "", "\n"
    except OSError as exc:
        raise EditRefused(exc.strerror or str(exc)) from exc
    if size > EDIT_BYTES:
        raise EditRefused(f"it is {human_size(size)}; the built-in editor "
                          f"takes up to {human_size(EDIT_BYTES)}. Set an "
                          f"outside editor in the settings (editor = vim) "
                          f"for bigger files.")
    try:
        with open(path, "rb") as handle:
            data = handle.read()
    except OSError as exc:
        raise EditRefused(exc.strerror or str(exc)) from exc
    if b"\0" in data:
        raise EditRefused("it is not a text file.")
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise EditRefused("it is not UTF-8 text.") from exc
    newline = "\r\n" if "\r\n" in text else "\n"
    return text.replace("\r\n", "\n"), newline


def save_text(path: str, text: str, newline: str = "\n") -> None:
    """Replace the file with ``text``, keeping its line ending and its
    permissions.  Raises OSError."""
    try:
        mode: Optional[int] = stat.S_IMODE(os.stat(path).st_mode)
    except FileNotFoundError:
        mode = None
    if newline != "\n":
        text = text.replace("\n", newline)
    directory = os.path.dirname(os.path.abspath(path))
    tmp = os.path.join(directory, f".{os.path.basename(path)}."
                                  f"{os.getpid()}.{threading.get_ident()}.tmp")
    try:
        with open(tmp, "w", encoding="utf-8", newline="") as handle:
            handle.write(text)
        if mode is not None:
            os.chmod(tmp, mode)
        os.replace(tmp, path)
    except OSError:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def modified(when: float) -> str:
    """A modification time for a listing: the time today, else the date."""
    if not when:
        return ""
    local = time.localtime(when)
    if time.strftime("%Y-%m-%d", local) == time.strftime("%Y-%m-%d"):
        return time.strftime("%H:%M", local)
    return time.strftime("%Y-%m-%d", local)
