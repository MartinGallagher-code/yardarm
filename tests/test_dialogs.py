# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Martin J. Gallagher
"""The modal dialogs, on a real screen with scripted keys."""

from __future__ import annotations

import curses

import pytest

from dropbuild import dialogs, helptext

from support import screen_text, script_keys, typed, with_curses_screen


def on_screen(fn, rows=30, cols=100):
    return with_curses_screen(rows, cols, fn)


def test_confirm(monkeypatch):
    script_keys(monkeypatch, ["y"])
    assert on_screen(lambda s: dialogs.confirm(s, "Q", "Sure?"))
    script_keys(monkeypatch, [27])
    assert not on_screen(lambda s: dialogs.confirm(s, "Q", "Sure?", True))
    script_keys(monkeypatch, [curses.KEY_LEFT, 10])
    assert on_screen(lambda s: dialogs.confirm(s, "Q", "Sure?"))
    script_keys(monkeypatch, ["x", 10])
    assert not on_screen(lambda s: dialogs.confirm(s, "Q", "Sure?"))


def test_prompt_editing(monkeypatch):
    script_keys(monkeypatch, typed("abc") + [curses.KEY_LEFT, 8, "X",
                                             curses.KEY_HOME, curses.KEY_DC,
                                             curses.KEY_END, "!",
                                             curses.KEY_RIGHT, 10])
    assert on_screen(lambda s: dialogs.prompt(s, "T", "Name:")) == "Xc!"
    script_keys(monkeypatch, [21] + typed("new") + [10])
    assert on_screen(lambda s: dialogs.prompt(
        s, "T", "Name:", default="old", notes=["a note"])) == "new"
    script_keys(monkeypatch, [27])
    assert on_screen(lambda s: dialogs.prompt(s, "T", "Name:")) is None


def test_menu(monkeypatch):
    options = ["Alpha", "Beta", "Gamma"]
    script_keys(monkeypatch, [curses.KEY_DOWN, curses.KEY_DOWN, 10])
    assert on_screen(lambda s: dialogs.menu(s, "M", options)) == 2
    script_keys(monkeypatch, [curses.KEY_END, curses.KEY_UP, "j",
                              curses.KEY_HOME, curses.KEY_NPAGE,
                              curses.KEY_PPAGE, 10])
    assert on_screen(lambda s: dialogs.menu(s, "M", options)) == 0
    script_keys(monkeypatch, ["g"])
    assert on_screen(lambda s: dialogs.menu(
        s, "M", options, keys=["a", "b", "g"], text="Pick one")) == 2
    script_keys(monkeypatch, [27])
    assert on_screen(lambda s: dialogs.menu(s, "M", options)) is None
    assert dialogs.menu(None, "M", []) is None


def test_a_long_menu_scrolls(monkeypatch):
    options = [f"Option {n}" for n in range(40)]
    script_keys(monkeypatch, [curses.KEY_NPAGE, curses.KEY_NPAGE, 10])
    choice = on_screen(lambda s: dialogs.menu(s, "M", options), rows=15)
    assert 10 < choice < 40


def test_accelerators():
    assert dialogs.accelerators(["Apple", "Avocado", "jam", "kiwi"]) == \
        ["a", "b", "c", "d"]


def test_dropdown(monkeypatch):
    items = [{"label": "~O~ne", "name": "one", "key": "F1"},
             {"sep": True},
             {"label": "~T~wo", "name": "two", "disabled": True},
             {"label": "T~h~ree", "name": "three", "checked": True}]
    script_keys(monkeypatch, [curses.KEY_DOWN, 10])
    assert on_screen(lambda s: dialogs.dropdown(s, items, 1, 2)) == "three"
    script_keys(monkeypatch, [curses.KEY_END, curses.KEY_HOME, " "])
    assert on_screen(lambda s: dialogs.dropdown(s, items, 1, 2)) == "one"
    script_keys(monkeypatch, ["t", "h"])
    assert on_screen(lambda s: dialogs.dropdown(s, items, 1, 95)) == "three"
    script_keys(monkeypatch, [curses.KEY_LEFT])
    assert on_screen(lambda s: dialogs.dropdown(s, items, 28, 2)) == \
        dialogs.PREVIOUS_MENU
    script_keys(monkeypatch, [curses.KEY_RIGHT])
    assert on_screen(lambda s: dialogs.dropdown(s, items, 1, 2)) == \
        dialogs.NEXT_MENU
    script_keys(monkeypatch, [27])
    assert on_screen(lambda s: dialogs.dropdown(s, items, 1, 2)) is None
    assert dialogs.dropdown(None, [], 1, 2) is None


def test_message_and_help(monkeypatch):
    def run(stdscr):
        dialogs.message(stdscr, "Hello", "Line one\nLine two")
        return screen_text(stdscr)
    script_keys(monkeypatch, [-1, curses.KEY_RESIZE, "x"])
    on_screen(run)
    long_text = "\n".join(f"line {n}" for n in range(80))
    script_keys(monkeypatch, [curses.KEY_NPAGE, curses.KEY_END, "x",
                              curses.KEY_HOME, 10])
    on_screen(lambda s: dialogs.message(s, "Long", long_text, error=True),
              rows=20)
    script_keys(monkeypatch, [curses.KEY_DOWN, 27])
    on_screen(lambda s: dialogs.help_screen(
        s, "Help", helptext.SECTIONS, helptext.INTRO), rows=20)


@pytest.mark.parametrize("width", [40, 80, 200])
def test_help_layout_fits(width):
    for row in dialogs.help_layout(helptext.SECTIONS, width,
                                   helptext.INTRO)[0][2]:
        for offset, text, _ in row:
            assert offset + len(text) <= width
