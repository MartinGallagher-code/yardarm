# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Martin J. Gallagher
"""The built-in text editor: the model, then the dialog on a real screen."""

from __future__ import annotations

import curses

from dropbuild import dialogs, textedit
from dropbuild.textedit import TextArea

from support import script_keys, typed, with_curses_screen


def keys(area: TextArea, *pressed) -> TextArea:
    for key in pressed:
        for k in (typed(key) if isinstance(key, str) else [key]):
            area.handle_key(k)
    return area


def test_typing_and_lines():
    area = keys(TextArea("", width=20), "hello", 10, "world")
    assert area.text() == "hello\nworld"
    assert area.modified
    keys(area, curses.KEY_UP, curses.KEY_END, "!")
    assert area.text() == "hello!\nworld"
    keys(area, curses.KEY_HOME, curses.KEY_DC, curses.KEY_RIGHT, "E")
    assert area.text() == "eEllo!\nworld"


def test_backspace_joins_lines():
    area = TextArea("ab\ncd", width=20)
    area.row, area.col = 1, 0
    keys(area, curses.KEY_BACKSPACE)
    assert area.text() == "abcd"
    assert (area.row, area.col) == (0, 2)
    keys(area, curses.KEY_END, curses.KEY_DC)
    assert area.text() == "abcd"


def test_delete_joins_lines_and_kill_line():
    area = TextArea("ab\ncd\nef", width=20)
    keys(area, curses.KEY_END, curses.KEY_DC)
    assert area.text() == "abcd\nef"
    # Ctrl-K takes the whole line, as nano's does.
    keys(area, curses.KEY_HOME, 11)
    assert area.text() == "ef"
    keys(area, 11)
    assert area.text() == ""


def test_wrapping_and_moving_through_wrapped_lines():
    area = TextArea("one two three four five six", width=10)
    segs = area.segments()
    assert len(segs) > 1
    assert all(end - start <= 9 for _, start, end in segs)
    keys(area, curses.KEY_DOWN)
    assert area.row == 0 and area.col > 0
    keys(area, curses.KEY_NPAGE)
    assert area.cursor_segment()[0] == len(area.segments()) - 1
    area.scroll_to_cursor(1)
    assert area.top == area.cursor_segment()[0]
    keys(area, curses.KEY_PPAGE)
    area.scroll_to_cursor(1)
    assert area.top == 0


def test_left_and_right_cross_lines():
    area = TextArea("ab\ncd", width=20)
    area.row, area.col = 1, 0
    keys(area, curses.KEY_LEFT)
    assert (area.row, area.col) == (0, 2)
    keys(area, curses.KEY_RIGHT)
    assert (area.row, area.col) == (1, 0)
    area.doc_end()
    assert (area.row, area.col) == (1, 2)
    area.doc_start()
    assert (area.row, area.col) == (0, 0)


def test_tab_and_keys_that_are_not_text():
    area = keys(TextArea("", width=20), 9)
    assert area.text() == textedit.TAB
    assert not area.handle_key(curses.KEY_F5)


def test_the_dialog_saves(monkeypatch):
    script_keys(monkeypatch, typed("Hello") + [10] + typed("there") + [19])
    result = with_curses_screen(
        30, 100, lambda s: textedit.edit_text(s, "Title", "", "A hint."))
    assert result == "Hello\nthere"


def test_the_dialog_cancels_and_asks_first(monkeypatch):
    answers = [False, True]
    monkeypatch.setattr(dialogs, "confirm", lambda *a, **k: answers.pop(0))
    script_keys(monkeypatch, typed("x") + [27, curses.KEY_RESIZE, -1, 27])
    result = with_curses_screen(
        30, 100, lambda s: textedit.edit_text(s, "Title", "start"))
    assert result is None
    assert answers == []


def test_the_dialog_unchanged_closes_at_once(monkeypatch):
    script_keys(monkeypatch, [27])
    assert with_curses_screen(
        30, 100, lambda s: textedit.edit_text(s, "T", "kept")) is None
    script_keys(monkeypatch, [curses.KEY_F2])
    assert with_curses_screen(
        30, 100, lambda s: textedit.edit_text(s, "T", "kept")) == "kept"
