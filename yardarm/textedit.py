# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Martin J. Gallagher
"""A soft-wrapping multi-line text editor, as a model and as a dialog.

Requirements, ticket descriptions, the fields of a ticket's design document,
notes and comments are all prose, so the editor wraps at word boundaries
rather than scrolling sideways.  :class:`TextArea` is the editing itself --
pure logic, no curses -- and :func:`edit_text` the dialog that shows it.

The text is kept as logical lines; what is drawn is *segments*, the visual
rows those lines wrap into at the current width.  The cursor lives in the
logical text (line, column) and is mapped to a segment to be drawn, which is
what lets the width change under it without the cursor losing its place.
"""

from __future__ import annotations

import curses
from typing import List, Tuple

from . import theme
from .util import read_key, typed_char

#: A visual row: (logical line, first column, end column).
Segment = Tuple[int, int, int]

TAB = "    "


class TextArea:
    """The text being edited and the cursor in it."""

    def __init__(self, text: str = "", width: int = 40,
                 tab: str = TAB) -> None:
        self.lines: List[str] = text.split("\n") if text else [""]
        #: What the Tab key types: spaces, or a tab for a file that uses them.
        self.tab = tab
        self.row = 0
        self.col = 0
        self.width = max(2, width)
        self.top = 0              # first visual row on screen
        self.goal: int | None = None
        self.modified = False

    # -- the text ------------------------------------------------------------
    def text(self) -> str:
        return "\n".join(self.lines)

    def set_width(self, width: int) -> None:
        self.width = max(2, width)

    # -- layout --------------------------------------------------------------
    def _wrap_line(self, index: int) -> List[Segment]:
        """One logical line as segments no wider than ``width - 1``.

        One cell is kept back so the cursor can sit past the last character
        of a full row without falling off the edge.
        """
        line = self.lines[index]
        room = self.width - 1
        if len(line) <= room:
            return [(index, 0, len(line))]
        out: List[Segment] = []
        start = 0
        while len(line) - start > room:
            chunk = line[start:start + room]
            space = chunk.rfind(" ")
            end = start + space + 1 if space > 0 else start + room
            out.append((index, start, end))
            start = end
        out.append((index, start, len(line)))
        return out

    def segments(self) -> List[Segment]:
        out: List[Segment] = []
        for index in range(len(self.lines)):
            out.extend(self._wrap_line(index))
        return out

    def cursor_segment(self, segs: List[Segment] | None = None) -> Tuple[int, int]:
        """The visual row the cursor is on, and its column within that row."""
        segs = self.segments() if segs is None else segs
        for i, (line, start, end) in enumerate(segs):
            if line != self.row:
                continue
            last = i + 1 >= len(segs) or segs[i + 1][0] != line
            if start <= self.col < end or (self.col == end and last):
                return i, self.col - start
        return 0, 0           # unreachable while the cursor is in the text

    def scroll_to_cursor(self, height: int) -> None:
        visual, _x = self.cursor_segment()
        height = max(1, height)
        if visual < self.top:
            self.top = visual
        elif visual >= self.top + height:
            self.top = visual - height + 1
        self.top = max(0, self.top)

    # -- moving --------------------------------------------------------------
    def _to_visual(self, visual: int, x: int, segs: List[Segment]) -> None:
        visual = max(0, min(visual, len(segs) - 1))
        line, start, end = segs[visual]
        last = visual + 1 >= len(segs) or segs[visual + 1][0] != line
        limit = end if last else max(start, end - 1)
        self.row = line
        self.col = min(start + x, limit)

    def move_vertical(self, rows: int) -> None:
        segs = self.segments()
        visual, x = self.cursor_segment(segs)
        if self.goal is None:
            self.goal = x
        self._to_visual(visual + rows, self.goal, segs)

    def move_left(self) -> None:
        self.goal = None
        if self.col > 0:
            self.col -= 1
        elif self.row > 0:
            self.row -= 1
            self.col = len(self.lines[self.row])

    def move_right(self) -> None:
        self.goal = None
        if self.col < len(self.lines[self.row]):
            self.col += 1
        elif self.row + 1 < len(self.lines):
            self.row += 1
            self.col = 0

    def home(self) -> None:
        self.goal = None
        segs = self.segments()
        visual, _ = self.cursor_segment(segs)
        self.col = segs[visual][1]

    def end(self) -> None:
        self.goal = None
        segs = self.segments()
        visual, _ = self.cursor_segment(segs)
        self._to_visual(visual, self.width, segs)

    def doc_start(self) -> None:
        self.goal = None
        self.row = self.col = 0

    def doc_end(self) -> None:
        self.goal = None
        self.row = len(self.lines) - 1
        self.col = len(self.lines[self.row])

    # -- editing -------------------------------------------------------------
    def insert(self, text: str) -> None:
        self.goal = None
        for i, part in enumerate(text.split("\n")):
            if i:
                self.newline()
            if part:
                line = self.lines[self.row]
                self.lines[self.row] = line[:self.col] + part + line[self.col:]
                self.col += len(part)
                self.modified = True

    def newline(self) -> None:
        self.goal = None
        line = self.lines[self.row]
        self.lines[self.row] = line[:self.col]
        self.lines.insert(self.row + 1, line[self.col:])
        self.row += 1
        self.col = 0
        self.modified = True

    def backspace(self) -> None:
        self.goal = None
        if self.col > 0:
            line = self.lines[self.row]
            self.lines[self.row] = line[:self.col - 1] + line[self.col:]
            self.col -= 1
            self.modified = True
        elif self.row > 0:
            previous = self.lines[self.row - 1]
            self.lines[self.row - 1] = previous + self.lines[self.row]
            del self.lines[self.row]
            self.row -= 1
            self.col = len(previous)
            self.modified = True

    def delete(self) -> None:
        self.goal = None
        line = self.lines[self.row]
        if self.col < len(line):
            self.lines[self.row] = line[:self.col] + line[self.col + 1:]
            self.modified = True
        elif self.row + 1 < len(self.lines):
            self.lines[self.row] = line + self.lines[self.row + 1]
            del self.lines[self.row + 1]
            self.modified = True

    def kill_line(self) -> None:
        """Ctrl-K: the whole logical line goes."""
        self.goal = None
        if len(self.lines) == 1:
            self.lines = [""]
        else:
            del self.lines[self.row]
            self.row = min(self.row, len(self.lines) - 1)
        self.col = 0
        self.modified = True

    # -- keys ----------------------------------------------------------------
    def handle_key(self, key, page: int = 10) -> bool:
        """Apply an editing key; whether it was one."""
        if key in (curses.KEY_UP,):
            self.move_vertical(-1)
        elif key in (curses.KEY_DOWN,):
            self.move_vertical(1)
        elif key == curses.KEY_PPAGE:
            self.move_vertical(-max(1, page))
        elif key == curses.KEY_NPAGE:
            self.move_vertical(max(1, page))
        elif key == curses.KEY_LEFT:
            self.move_left()
        elif key == curses.KEY_RIGHT:
            self.move_right()
        elif key in (curses.KEY_HOME, 1):            # Home, Ctrl-A
            self.home()
        elif key in (curses.KEY_END, 5):             # End, Ctrl-E
            self.end()
        elif key in (getattr(curses, "KEY_SHOME", -2), 535, 536):
            self.doc_start()
        elif key in (getattr(curses, "KEY_SEND", -2), 530, 531):
            self.doc_end()
        elif key in (10, 13, curses.KEY_ENTER):
            self.newline()
        elif key in (curses.KEY_BACKSPACE, 127, 8):
            self.backspace()
        elif key == curses.KEY_DC:
            self.delete()
        elif key == 11:                              # Ctrl-K
            self.kill_line()
        elif key == 9:
            self.insert(self.tab)
        else:
            char = typed_char(key)
            if char is None:
                return False
            self.insert(char)
        return True


#: Keys that save the editor: F2 and Ctrl-S (19).
SAVE_KEYS = (curses.KEY_F2, 19)


def edit_text(stdscr, title: str, text: str = "", hint: str = "",
              tab: str = TAB) -> str | None:
    """Edit ``text`` in a large dialog; the new text, or None if cancelled.

    F2 or Ctrl-S saves, Esc cancels -- asking first when something changed.
    ``hint`` is said above the text: what belongs in it.  ``tab`` is what
    the Tab key types.  A tab in the text is drawn as one marked cell, so
    the cursor stays where the text says it is.
    """
    from . import dialogs

    def open_window():
        max_y, max_x = stdscr.getmaxyx()
        return dialogs._center(stdscr, max(6, max_y - 4),
                               max(20, min(max_x - 4, 110)))

    area = TextArea(text, tab=tab)
    win = open_window()
    dialogs._cursor(1)
    try:
        while True:
            win_h, win_w = win.getmaxyx()
            hint_rows = theme_hint_rows(hint, win_w - 6)
            body_top = 1 + len(hint_rows)
            body_h = max(1, win_h - body_top - 1)
            area.set_width(max(2, win_w - 4))
            area.scroll_to_cursor(body_h)
            dialogs._box(win, title + (" *" if area.modified else ""),
                         "F2/Ctrl-S save  Esc cancel  Ctrl-K cut line")
            for i, hint_line in enumerate(hint_rows):
                theme.paint(win, 1 + i, 3, hint_line, "dialogdim")
            segs = area.segments()
            for i in range(body_h):
                visual = area.top + i
                content = ""
                if visual < len(segs):
                    line, start, end = segs[visual]
                    content = area.lines[line][start:end].replace(
                        "\t", theme.glyph("tab"))
                theme.paint(win, body_top + i, 1, content, "input", win_w - 3)
            theme.scrollbar(win, body_top, win_w - 2, body_h, area.top,
                            body_h, len(segs))
            visual, x = area.cursor_segment(segs)
            try:
                win.move(body_top + visual - area.top, 1 + x)
            except curses.error:
                pass
            win.refresh()
            key = read_key(win)
            if key in SAVE_KEYS:
                return area.text()
            if key == 27:
                if not area.modified or dialogs.confirm(
                        stdscr, "Discard changes",
                        "Throw away what you typed here?"):
                    return None
                stdscr.touchwin()
                stdscr.noutrefresh()
                win = open_window()
                continue
            if key == curses.KEY_RESIZE:
                stdscr.touchwin()
                stdscr.noutrefresh()
                win = open_window()
                continue
            if key == -1:
                continue
            area.handle_key(key, page=body_h - 1)
    finally:
        dialogs._cursor(0)


def theme_hint_rows(hint: str, width: int) -> List[str]:
    """The hint wrapped for the dialog, at most four rows of it."""
    if not hint:
        return []
    from .util import wrap
    return wrap(hint, max(1, width))[:4]
