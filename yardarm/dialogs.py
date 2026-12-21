# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Martin J. Gallagher
"""Modal dialogs: messages, the help, confirmations, prompts, menus, drop-downs.

Ported from Meridian Commander, and drawn the way Turbo Vision drew them: a
grey box with a double-line frame, a close box in the top-left corner, the
caption between ``╡ ╞`` brackets, red accelerator letters, blue input fields,
and green buttons with their own drop shadow.  The box casts no shadow on the
screen around it (DB-035): what lies around and beneath a dialog keeps its
colours while it is open, and is put back exactly as it was when it closes.
Text is measured in columns, not characters, so a wide character cannot push
a border out of line.

Each one draws a centred window over the screen, runs its own small key loop
and returns a value.  The background work does not wait for them: the engine
runs on threads of its own, so a dialog left open on the screen holds up
nothing but the drawing.
"""

from __future__ import annotations

import curses
import functools
import textwrap
from dataclasses import dataclass
from typing import Any, Callable, List, Sequence, Tuple, TypeVar

from . import theme
from .util import read_key, typed_char, wrap


def _restore(stdscr) -> None:
    """Put back the screen a dialog covered, from the screen's own copy,
    which nothing a dialog does has changed."""
    try:
        stdscr.touchwin()
        stdscr.noutrefresh()
        curses.doupdate()
    except (curses.error, AttributeError):
        pass


_F = TypeVar("_F", bound=Callable[..., Any])


def _restores(fn: _F) -> _F:
    """Have dialog ``fn`` (taking the screen first) put the screen it
    covered back when it closes, however it closes; so a dialog that opens
    another leaves no trace of itself behind the next."""
    @functools.wraps(fn)
    def wrapper(stdscr, *args, **kwargs):
        try:
            return fn(stdscr, *args, **kwargs)
        finally:
            _restore(stdscr)
    return wrapper  # type: ignore[return-value]


def _center(stdscr, height: int, width: int):
    """A centred window, never larger than the screen nor smaller than a cell."""
    max_y, max_x = stdscr.getmaxyx()
    width = max(1, min(width, max_x - 2))
    height = max(1, min(height, max_y - 2))
    y = max(0, (max_y - height) // 2)
    x = max(0, (max_x - width) // 2)
    win = curses.newwin(height, width, y, x)
    win.keypad(True)
    theme.background(win, "dialog")
    win.attrset(theme.attr("dialog"))
    return win


def _box(win, title: str = "", footer: str = "") -> None:
    """Erase the window and draw the framed grey box the dialogs live in."""
    win.erase()
    h, w = win.getmaxyx()
    theme.frame(win, 0, 0, h, w, "dialogframe", title=title,
                title_role="dialogtitle", footer=footer,
                footer_role="dialogdim")


def _buttons(win, y: int, specs: List[Tuple[str, bool]], width: int) -> None:
    """A centred row of push buttons; ``specs`` is (caption, focused) pairs."""
    widths = [max(10, len(theme.strip_hotkey(caption)) + 4)
              for caption, _ in specs]
    total = sum(widths) + 2 * (len(widths) - 1)
    x = max(2, (width - total) // 2)
    for (caption, focused), bw in zip(specs, widths):
        x = theme.button(win, y, x, caption, width=bw, focused=focused)


# -- scrolling text ------------------------------------------------------------

#: One run of text in a row: its column within the row, the text, its role.
Segment = Tuple[int, str, str]
#: A row of text: the runs it is painted as, left to right.
Row = Tuple[Segment, ...]
#: A column of rows: where it starts, how wide it may paint, and its rows.
Column = Tuple[int, int, List[Row]]

CLOSE_KEYS = (27, 10, 13, curses.KEY_ENTER)
CLOSE_HINT = "Esc/Enter close"
SCROLL_HINT = "Up/Down PgUp/PgDn Home/End"


def scrolled(key, top: int, body: int, total: int) -> int | None:
    """Where a scroll key moves the top row, or None for any other key."""
    if key in (curses.KEY_UP, ord("k")):
        top -= 1
    elif key in (curses.KEY_DOWN, ord("j")):
        top += 1
    elif key == curses.KEY_PPAGE:
        top -= max(1, body)
    elif key == curses.KEY_NPAGE:
        top += max(1, body)
    elif key == curses.KEY_HOME:
        top = 0
    elif key == curses.KEY_END:
        top = total
    else:
        return None
    return top


@_restores
def _pager(stdscr, title: str, width: int,
           layout: Callable[[int], List[Column]], idle_footer: str,
           any_key: bool) -> None:
    """Show text laid out by ``layout``, scrolling whatever does not fit."""
    laid: dict = {}

    def columns(text_width: int) -> List[Column]:
        text_width = max(1, text_width)
        if text_width not in laid:
            laid[text_width] = layout(text_width)
        return laid[text_width]

    def rows_in(cols: List[Column]) -> int:
        return max((len(rows) for _, _, rows in cols), default=0)

    def open_window():
        room = max(1, min(width, stdscr.getmaxyx()[1] - 2))
        cols = columns(room - 6)
        used = max((x + col_w for x, col_w, _ in cols), default=0) + 6
        return _center(stdscr, rows_in(cols) + 5, min(room, used))

    win = open_window()
    top = 0
    while True:
        win_h, win_w = win.getmaxyx()
        cols = columns(win_w - 6)
        total = rows_in(cols)
        body = max(0, win_h - 5)
        top = max(0, min(top, total - body))
        scrolling = total > body
        shown = min(body, total - top)
        footer = idle_footer
        if scrolling:
            footer = f"{top + shown}/{total}  {CLOSE_HINT}"
            if len(footer) + 2 + len(SCROLL_HINT) + 4 <= win_w - 3:
                footer += f"  {SCROLL_HINT}"
        _box(win, title, footer)
        for x, col_w, rows in cols:
            for i, row in enumerate(rows[top:top + shown]):
                for offset, text, role in row:
                    room = max(0, min(col_w, win_w - 6 - x) - offset)
                    theme.paint(win, 1 + i, 3 + x + offset,
                                theme.clip(text, room), role)
        if scrolling:
            theme.scrollbar(win, 1, win_w - 2, body, top, body, total)
        _buttons(win, min(win_h - 3, min(total, body) + 2), [("~O~K", True)],
                 win_w)
        win.refresh()
        k = read_key(win)
        if k in CLOSE_KEYS or (any_key and not scrolling and k != -1):
            return
        if k == curses.KEY_RESIZE:
            stdscr.touchwin()
            stdscr.noutrefresh()
            win = open_window()
            continue
        moved = scrolled(k, top, body, total)
        if moved is not None:
            top = moved


def message(stdscr, title: str, text: str, error: bool = False) -> None:
    """Show a modal message; one taller than the screen scrolls."""
    lines = text.split("\n")
    width = max(theme.cells(title) + 8,
                max((theme.cells(line) for line in lines), default=0) + 6, 34)
    role = "dialogerror" if error else "dialog"
    rows: List[Row] = [((0, line, role),) for line in lines]
    _pager(stdscr, title, width, lambda text_width: [(0, text_width, rows)],
           "press any key", any_key=True)


# -- the help ------------------------------------------------------------------

@dataclass(frozen=True)
class HelpSection:
    """A titled part of the help: (keys, what they do) pairs, and a note."""

    title: str
    entries: Tuple[Tuple[str, str], ...]
    note: str = ""


HELP_INDENT = 2
HELP_KEYS = 15
HELP_TEXT_MIN = 20
HELP_GUTTER = 3
HELP_COLUMN_MIN = 60
HELP_COLUMN_MAX = 90


def _wrap(text: str, width: int) -> List[str]:
    return textwrap.wrap(text, max(1, width), break_on_hyphens=False) or [""]


def _help_section(section: HelpSection, width: int) -> List[Row]:
    beside = width >= HELP_INDENT + HELP_KEYS + HELP_TEXT_MIN
    hang = (HELP_INDENT + HELP_KEYS if beside
            else max(0, min(2 * HELP_INDENT, width - 1)))
    indent = min(HELP_INDENT, hang)
    rows: List[Row] = [((0, section.title, "dialogtitle"),)]
    if section.note:
        rows += [((indent, line, "dialog"),)
                 for line in _wrap(section.note, width - indent)]
    for keys, text in section.entries:
        lines = _wrap(text, width - hang)
        keys_cell = (indent, keys, "dialoghot")
        if beside and len(keys) < HELP_KEYS:
            rows.append((keys_cell, (hang, lines[0], "dialog")))
            lines = lines[1:]
        else:
            rows.append((keys_cell,))
        rows += [((hang, line, "dialog"),) for line in lines]
    return rows


def _stacked(blocks: List[List[Row]]) -> List[Row]:
    rows: List[Row] = []
    for block in blocks:
        if rows:
            rows.append(())
        rows += block
    return rows


def help_layout(sections: Sequence[HelpSection], width: int,
                intro: str = "") -> List[Column]:
    """The help laid out for a text area ``width`` cells wide: two columns
    side by side where each can be :data:`HELP_COLUMN_MIN` wide."""
    width = max(1, width)
    two = (width - HELP_GUTTER) // 2 >= HELP_COLUMN_MIN and len(sections) > 1
    col_w = min((width - HELP_GUTTER) // 2 if two else width, HELP_COLUMN_MAX)
    blocks = [_help_section(section, col_w) for section in sections]
    if intro:
        blocks.insert(0, [((0, line, "dialog"),)
                          for line in _wrap(intro, col_w)])
    if not two:
        return [(0, col_w, _stacked(blocks))]
    first = 2 if intro else 1
    split = min(range(first, len(blocks)),
                key=lambda at: max(len(_stacked(blocks[:at])),
                                   len(_stacked(blocks[at:]))))
    return [(0, col_w, _stacked(blocks[:split])),
            (col_w + HELP_GUTTER, col_w, _stacked(blocks[split:]))]


def help_screen(stdscr, title: str, sections: Sequence[HelpSection],
                intro: str = "") -> None:
    width = 2 * HELP_COLUMN_MAX + HELP_GUTTER + 6
    _pager(stdscr, title, width,
           lambda text_width: help_layout(sections, text_width, intro),
           CLOSE_HINT, any_key=False)


# -- questions -----------------------------------------------------------------

CONFIRM_WIDTH = 70          # a confirmation's text is wrapped to this

@_restores
def confirm(stdscr, title: str, text: str, default_yes: bool = False) -> bool:
    """Yes/No confirmation.  Returns True for yes.

    A line longer than the dialog can hold is wrapped, so a question can be
    written as one sentence.
    """
    screen_w = stdscr.getmaxyx()[1]
    lines = wrap(text, min(CONFIRM_WIDTH, max(20, screen_w - 10)))
    width = max(theme.cells(title) + 8,
                max((theme.cells(line) for line in lines), default=0) + 6, 36)
    height = len(lines) + 5
    win = _center(stdscr, height, width)
    choice = default_yes
    while True:
        _box(win, title)
        win_h, win_w = win.getmaxyx()
        body = lines[: max(0, win_h - 5)]
        for i, line in enumerate(body):
            theme.paint(win, 1 + i, 3, theme.clip(line, win_w - 6), "dialog")
        _buttons(win, min(win_h - 3, len(body) + 2),
                 [("~Y~es", choice), ("~N~o", not choice)], win_w)
        win.refresh()
        k = read_key(win)
        if k in (curses.KEY_LEFT, curses.KEY_RIGHT, 9):
            choice = not choice
        elif k in (ord("y"), ord("Y")):
            return True
        elif k in (ord("n"), ord("N"), 27, 3):        # 3: Ctrl-C
            return False
        elif k in (10, 13, curses.KEY_ENTER):
            return choice


@_restores
def prompt(stdscr, title: str, label: str, default: str = "",
           notes: List[str] | None = None,
           secret: bool = False) -> str | None:
    """Single-line text input.  Returns the string, or None if cancelled.
    ``secret`` shows a dot for each character, for a key or password."""
    notes = notes or []
    width = max(theme.cells(title) + 8, theme.cells(label) + 6, 56,
                *(theme.cells(note) + 6 for note in notes))
    height = 5 + len(notes)
    win = _center(stdscr, height, width)
    buf = list(default)
    pos = len(buf)
    _cursor(1)
    try:
        while True:
            _box(win, title, "Enter=OK  Esc=Cancel")
            win_h, w = win.getmaxyx()
            theme.paint(win, 1, 3, theme.clip(label, w - 6), "dialog")
            for row, note in enumerate(notes[: max(0, win_h - 5)], start=3):
                theme.paint(win, row, 3, theme.clip(note, w - 6),
                            "dialogdim")
            field_w = max(1, w - 6)
            shown = "•" * len(buf) if secret else "".join(buf)
            start = max(0, pos - field_w + 1)
            visible = shown[start: start + field_w]
            theme.paint(win, 2, 3, visible, "input", field_w)
            caret = min(pos - start, field_w - 1)
            theme.paint(win, 2, 3 + caret,
                        visible[caret] if caret < len(visible) else " ",
                        "inputcursor")
            try:
                win.move(2, 3 + caret)
            except curses.error:
                pass
            win.refresh()
            k = read_key(win)
            if k in (10, 13, curses.KEY_ENTER):
                return "".join(buf)
            if k == 27:
                return None
            if k in (curses.KEY_BACKSPACE, 127, 8):
                if pos > 0:
                    del buf[pos - 1]
                    pos -= 1
            elif k == curses.KEY_DC:
                if pos < len(buf):
                    del buf[pos]
            elif k == curses.KEY_LEFT:
                pos = max(0, pos - 1)
            elif k == curses.KEY_RIGHT:
                pos = min(len(buf), pos + 1)
            elif k in (curses.KEY_HOME, 1):
                pos = 0
            elif k in (curses.KEY_END, 5):
                pos = len(buf)
            elif k == 21:                       # Ctrl-U: clear the field
                buf, pos = [], 0
            else:
                char = typed_char(k)
                if char is not None:
                    buf.insert(pos, char)
                    pos += 1
    finally:
        _cursor(0)


def _cursor(visibility: int) -> None:
    try:
        curses.curs_set(visibility)
    except curses.error:
        pass


NAVIGATION_KEYS = "jk"


def accelerators(names: List[str], reserved: str = "") -> List[str | None]:
    """One shortcut letter per name -- its own initial wherever that is free,
    then the rest of the alphabet in order; None when the letters run out."""
    taken = set(NAVIGATION_KEYS) | set(reserved)
    keys: List[str | None] = [None] * len(names)
    for i, name in enumerate(names):
        initial = name[:1].lower()
        if initial.isascii() and initial.isalpha() and initial not in taken:
            taken.add(initial)
            keys[i] = initial
    spare = (c for c in "abcdefghilmnopqrstuvwxyz" if c not in taken)
    for i, key in enumerate(keys):
        if key is None:
            keys[i] = next(spare, None)
    return keys


@_restores
def menu(stdscr, title: str, options: List[str],
         keys: List[str | None] | None = None, text: str = "",
         start: int = 0,
         on_move: Callable[[int], None] | None = None) -> int | None:
    """Vertical single-choice menu.  Returns the selected index or None.

    ``keys`` gives a shortcut letter per option, drawn down the left; pressing
    one chooses that option at once.  ``text`` is shown above the options.
    A list too long for the screen scrolls and grows a scrollbar.
    ``on_move`` is told each option the cursor moves to -- to preview it --
    and may redraw the screen behind the menu.
    """
    if not options:
        return None
    header = text.split("\n") + [""] if text else []
    rows: List[str] = []
    for i, option in enumerate(options):
        key = keys[i] if keys else None
        if key:
            rows.append(f"{key}  {option}")
        elif keys:
            rows.append(f"   {option}")
        else:
            rows.append(option)
    width = max(theme.cells(title) + 8,
                max((theme.cells(shown) for shown in rows), default=0) + 7,
                max((theme.cells(line) for line in header), default=0) + 6,
                32)
    win = _center(stdscr, len(options) + 2 + len(header), width)
    win_h, win_w = win.getmaxyx()
    first = 1 + min(len(header), max(0, win_h - 3))
    body = max(1, win_h - 1 - first)
    row_w = win_w - 4
    idx = max(0, min(start, len(options) - 1))
    shown = idx
    top = 0
    while True:
        top = max(min(top, idx), idx - body + 1, 0)
        scrolling = len(options) > body
        _box(win, title, f"{idx + 1}/{len(options)}" if scrolling else "")
        for row, line in enumerate(header[: first - 1]):
            theme.paint(win, 1 + row, 3, theme.clip(line, win_w - 6),
                        "dialog")
        for row in range(min(body, len(options) - top)):
            i = top + row
            selected = i == idx
            role = "sel" if selected else "input"
            label = theme.fit(f" {rows[i]} ", row_w)
            theme.paint(win, first + row, 1, label, role)
            if keys and keys[i]:
                theme.paint(win, first + row, 2, keys[i] or "",
                            "selhot" if selected else "dialoghot")
        theme.scrollbar(win, first, win_w - 2, body, top, body, len(options))
        win.refresh()
        k = read_key(win)
        pressed = (typed_char(k) or "").lower()
        if keys and pressed and pressed not in NAVIGATION_KEYS:
            for i, key in enumerate(keys):
                if key == pressed:
                    return i
        if k in (curses.KEY_UP, ord("k")):
            idx = (idx - 1) % len(options)
        elif k in (curses.KEY_DOWN, ord("j")):
            idx = (idx + 1) % len(options)
        elif k == curses.KEY_PPAGE:
            idx = max(0, idx - body)
        elif k == curses.KEY_NPAGE:
            idx = min(len(options) - 1, idx + body)
        elif k == curses.KEY_HOME:
            idx = 0
        elif k == curses.KEY_END:
            idx = len(options) - 1
        elif k in (10, 13, curses.KEY_ENTER):
            return idx
        elif k == 27:
            return None
        if on_move is not None and idx != shown:
            on_move(idx)
            win.touchwin()
        shown = idx


# -- drop-down menus -----------------------------------------------------------

PREVIOUS_MENU = "<prev>"
NEXT_MENU = "<next>"


def _next_item(items: List[dict], start: int, step: int,
               enabled: bool = False) -> int:
    """The next item after ``start`` going ``step`` (and wrapping round) that
    is not a separator -- nor greyed out, with ``enabled``; ``start`` when
    there is none.

    The cursor moves over greyed-out items, as Turbo Vision's does: they
    cannot be chosen, but a menu of them still answers the arrow keys.
    """
    n = len(items)
    i = start
    for _ in range(n):
        i = (i + step) % n
        if not items[i].get("sep") and not (enabled
                                            and items[i].get("disabled")):
            return i
    return start


def _scrolled(top: int, sel: int, rows: int, count: int) -> int:
    """The first item shown, so that ``sel`` is among the ``rows`` shown and
    no space is left empty below the last item."""
    if sel >= 0:
        if sel < top:
            top = sel
        elif sel >= top + rows:
            top = sel - rows + 1
    return max(0, min(top, count - rows))


@_restores
def dropdown(stdscr, items: List[dict], y: int, x: int) -> str | None:
    """Open a drop-down at (y, x) and return the chosen item's name.

    Each item is a dict of ``label`` (with a ``~H~ot`` marker), ``name``, and
    optionally ``key`` (shortcut text), ``sep``, ``disabled`` and ``checked``.
    Returns None when the user gives up, or one of the sentinels above when
    they arrow off the sides.  The arrow keys move over greyed-out items
    too; Enter on one does nothing.  A menu taller than the room below
    ``y`` keeps to that room and scrolls, with arrows on its frame where
    there is more: it never covers the menu bar.
    """
    entries = list(items)
    if not entries:
        return None
    width = max(
        theme.cells(theme.strip_hotkey(i.get("label", "")))
        + (theme.cells(i.get("key", "")) + 4 if i.get("key") else 0) + 4
        for i in entries)
    width = max(width, 14)
    max_y, max_x = stdscr.getmaxyx()
    # Two rows of frame and at least one item, as far as the screen allows.
    height = max(min(len(entries) + 2, max_y - y), min(3, max_y))
    y = min(y, max(0, max_y - height))
    x = min(x, max(0, max_x - width))
    win = curses.newwin(height, min(width, max_x - x), y, x)
    win.keypad(True)
    theme.background(win, "menu")

    sel = _next_item(entries, -1, 1, enabled=True)
    if sel < 0:                     # all greyed out: the cursor still shows
        sel = _next_item(entries, -1, 1)
    top = 0
    while True:
        win.erase()
        h, w = win.getmaxyx()
        rows = max(1, h - 2)
        top = _scrolled(top, sel, rows, len(entries))
        theme.frame(win, 0, 0, h, w, "menu", double=False)
        if top > 0:
            theme.paint(win, 0, w - 3, theme.glyph("up"), "menu")
        if top + rows < len(entries):
            theme.paint(win, h - 1, w - 3, theme.glyph("down"), "menu")
        for i, item in enumerate(entries[top:top + rows], start=top):
            row = 1 + i - top
            if item.get("sep"):
                theme.paint(win, row, 0,
                            theme.glyph("lt1") + theme.glyph("h1") * (w - 2)
                            + theme.glyph("rt1"), "menusep")
                continue
            chosen = i == sel
            if item.get("disabled"):
                role = hot = "menuseldim" if chosen else "menudim"
            else:
                role = "menusel" if chosen else "menu"
                hot = "menuselhot" if chosen else "menuhot"
            theme.fill(win, row, 1, w - 2, role)
            theme.paint_caption(win, row, 3, item.get("label", ""), role, hot)
            if item.get("checked"):
                theme.paint(win, row, 1, theme.glyph("check"), role)
            shortcut = item.get("key", "")
            if shortcut and len(shortcut) + 4 < w:
                theme.paint(win, row, w - 1 - len(shortcut) - 1, shortcut,
                            role if item.get("disabled") else
                            ("menusel" if chosen else "menushortcut"))
        win.refresh()
        k = read_key(win)
        if k in (27, 3):
            return None
        if k == curses.KEY_UP:
            sel = _next_item(entries, sel, -1)
        elif k == curses.KEY_DOWN:
            sel = _next_item(entries, sel, 1)
        elif k == curses.KEY_HOME:
            sel = _next_item(entries, -1, 1)
        elif k == curses.KEY_END:
            sel = _next_item(entries, len(entries), -1)
        elif k == curses.KEY_LEFT:
            return PREVIOUS_MENU
        elif k == curses.KEY_RIGHT:
            return NEXT_MENU
        elif k in (10, 13, curses.KEY_ENTER, ord(" ")):
            item = entries[sel] if sel >= 0 else {"sep": True}
            if not item.get("sep") and not item.get("disabled"):
                return item.get("name", "")
        elif typed_char(k) is not None:
            letter = (typed_char(k) or "").lower()
            for item in entries:
                if theme.hotkey_letter(item.get("label", "")) == letter:
                    if item.get("disabled"):
                        break
                    return item.get("name", "")
