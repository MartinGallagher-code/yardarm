# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Martin J. Gallagher
"""Small helpers shared by the UI: keys, truncation, wrapping, times."""

from __future__ import annotations

import curses
import textwrap
import time
from datetime import datetime
from typing import List


def read_key(win) -> int | str:
    """The next key from ``win``, decoded from the terminal's encoding.

    ``get_wch`` decodes a multi-byte character into one, where ``getch``
    would hand back its bytes one at a time.  A decoded character below
    U+0100 comes back as its ordinal, exactly what ``getch`` returned for it,
    so every ``key == 27`` still means what it did; only a character from
    U+0100 up comes back as the ``str`` itself.  A wait that times out is -1.
    """
    reader = getattr(win, "get_wch", None)
    if reader is None:
        return win.getch()
    try:
        key = reader()
    except curses.error:
        return -1
    if isinstance(key, str):
        return ord(key) if ord(key) < 256 else key
    return key


def typed_char(key: int | str) -> str | None:
    """The character ``key`` stands for, or ``None`` when it is not text.

    A number from ``KEY_MIN`` up is a key code -- a resize, an arrow -- and
    must never be typed into a field as ``chr(410)``.
    """
    if isinstance(key, str):
        return key
    if 32 <= key < 127 or 127 < key < curses.KEY_MIN:
        return chr(key)
    return None


def tokens(count: int) -> str:
    """A token count short enough for a card: 950, 12k, 1.4M."""
    if count < 1000:
        return str(count)
    if count < 100_000:
        return f"{count / 1000:.1f}k".replace(".0k", "k")
    if count < 1_000_000:
        return f"{count // 1000}k"
    return f"{count / 1_000_000:.1f}M".replace(".0M", "M")


def truncate(text: str, width: int) -> str:
    """Truncate ``text`` to ``width`` columns, marking a cut with ``~``."""
    if width <= 0:
        return ""
    if len(text) <= width:
        return text
    if width == 1:
        return "~"
    return text[: width - 1] + "~"


def ljust(text: str, width: int) -> str:
    return truncate(text, width).ljust(width)


def rjust(text: str, width: int) -> str:
    return truncate(text, width).rjust(width)


def wrap(text: str, width: int) -> List[str]:
    """``text`` wrapped to ``width``, its own line breaks kept.

    Blank lines stay blank, so paragraphs stay paragraphs; hyphens are not
    break points, so ``TA-003`` stays whole.
    """
    width = max(1, width)
    out: List[str] = []
    for line in text.split("\n"):
        if not line.strip():
            out.append("")
            continue
        indent = len(line) - len(line.lstrip(" "))
        out.extend(textwrap.wrap(line, width, break_on_hyphens=False,
                                 subsequent_indent=" " * min(indent, width // 2),
                                 drop_whitespace=True) or [""])
    return out


def now() -> float:
    return time.time()


def stamp(when: float | None = None) -> str:
    """A local timestamp for files and logs: ``2026-12-17 19:52:01``."""
    return datetime.fromtimestamp(now() if when is None else when) \
        .strftime("%Y-%m-%d %H:%M:%S")


def short_time(when: float | None) -> str:
    """A compact time: ``19:52`` today, ``Dec 17`` otherwise."""
    if not when:
        return "-"
    moment = datetime.fromtimestamp(when)
    if moment.date() == datetime.now().date():
        return moment.strftime("%H:%M")
    return moment.strftime("%b %d")


def duration(seconds: float) -> str:
    """A running time: 45s, 3m07s, 2h05m."""
    whole = max(0, int(seconds))
    if whole < 60:
        return f"{whole}s"
    minutes, whole = divmod(whole, 60)
    if minutes < 60:
        return f"{minutes}m{whole:02d}s"
    hours, minutes = divmod(minutes, 60)
    return f"{hours}h{minutes:02d}m"


def ago(when: float | None) -> str:
    """How long ago ``when`` was: ``just now``, ``5m ago``, ``3d ago``."""
    if not when:
        return "never"
    delta = max(0, now() - when)
    if delta < 45:
        return "just now"
    if delta < 3600:
        return f"{int(delta // 60) or 1}m ago"
    if delta < 86400:
        return f"{int(delta // 3600)}h ago"
    return f"{int(delta // 86400)}d ago"


def plural(count: int, word: str, many: str | None = None) -> str:
    return f"{count} {word if count == 1 else (many or word + 's')}"
