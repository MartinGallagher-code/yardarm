# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Martin J. Gallagher
"""The modal dialogs, on a real screen with scripted keys."""

from __future__ import annotations

import curses

import pytest

from yardarm import dialogs, helptext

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


def test_a_long_question_is_wrapped(monkeypatch):
    painted = []
    real = dialogs.theme.paint
    monkeypatch.setattr(dialogs.theme, "paint", lambda win, y, x, text, *a,
                        **k: (painted.append(text), real(win, y, x, text,
                                                         *a, **k)))
    sentence = " ".join(["Nothing is deleted or changed."] * 6)
    script_keys(monkeypatch, ["y"])
    assert on_screen(lambda s: dialogs.confirm(s, "Archive?", sentence))
    body = [text for text in painted if "deleted" in text]
    assert len(body) >= 3
    assert all(len(text) <= dialogs.CONFIRM_WIDTH for text in body)
    assert " ".join(body).split() == sentence.split()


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
    # Down stops on the greyed-out Two; Enter there does nothing.
    script_keys(monkeypatch, [curses.KEY_DOWN, 10, curses.KEY_DOWN, 10])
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


def test_a_menu_taller_than_the_screen_scrolls(monkeypatch):
    """A drop-down with more items than the rows below the menu bar keeps
    below it and scrolls, rather than covering the bar or losing its last
    items (the Project menu on an 80 by 24 terminal)."""
    items = [{"label": f"Item {n:02d}", "name": f"item{n:02d}"}
             for n in range(30)]
    opened: list = []
    real_newwin = curses.newwin

    def newwin(*args):
        opened.append(args)
        return real_newwin(*args)

    monkeypatch.setattr(curses, "newwin", newwin)
    drawn: list = []
    real = dialogs.theme.paint_caption

    def caption(win, y, x, text, role, hot):
        drawn.append(text)
        return real(win, y, x, text, role, hot)

    monkeypatch.setattr(dialogs.theme, "paint_caption", caption)
    script_keys(monkeypatch, [curses.KEY_END, 10])
    chosen = on_screen(lambda s: dialogs.dropdown(s, items, 1, 2), rows=24,
                       cols=80)
    assert chosen == "item29"
    height, _width, top, _left = opened[-1]
    assert (top, height) == (1, 23)             # the bar stays; 21 items
    first, last = drawn[:21], drawn[21:]
    assert first == [f"Item {n:02d}" for n in range(21)]
    assert last == [f"Item {n:02d}" for n in range(9, 30)]
    # Up from the top wraps to the end, and the window follows: read from
    # the window itself, every row is an item, none left over from before.
    drawn.clear()
    windows = script_keys(monkeypatch, [curses.KEY_UP, 10])
    seen: list = []

    def scrolled(s):
        chosen = dialogs.dropdown(s, items, 1, 2)
        win = windows[-1]
        seen.extend(win.instr(r, 0).decode().strip(" │┌┐└┘─▲▼")
                    for r in range(win.getmaxyx()[0]))
        return chosen

    assert on_screen(scrolled, rows=24, cols=80) == "item29"
    assert drawn[-1] == "Item 29"
    assert [row.strip() for row in seen[1:-1]] == \
        [f"Item {n:02d}" for n in range(9, 30)]
    # A menu that fits is drawn whole, as before.
    script_keys(monkeypatch, [10])
    assert on_screen(lambda s: dialogs.dropdown(s, items[:5], 1, 2),
                     rows=24, cols=80) == "item00"
    assert opened[-1][:3:2] == (7, 1)


def test_the_arrows_move_over_greyed_out_items(monkeypatch):
    """A menu that is mostly greyed out -- the Ticket menu with no ticket
    chosen -- still answers Up and Down, and draws the greyed item under
    the cursor in a colour of its own."""
    items = [{"label": "~N~ew ticket...", "name": "new_ticket", "key": "n"},
             {"label": "~O~pen", "name": "open_ticket", "disabled": True},
             {"sep": True},
             {"label": "~M~ove to...", "name": "move", "disabled": True,
              "key": "m"}]
    drawn: list = []
    real = dialogs.theme.paint_caption

    def caption(win, y, x, text, role, hot):
        drawn.append((text, role))
        return real(win, y, x, text, role, hot)

    monkeypatch.setattr(dialogs.theme, "paint_caption", caption)
    script_keys(monkeypatch, [curses.KEY_DOWN, 10, "o"])
    assert on_screen(lambda s: dialogs.dropdown(s, items, 1, 2)) is None
    assert ("~O~pen", "menuseldim") in drawn
    assert ("~M~ove to...", "menudim") in drawn
    # Down skips the separator, wraps round, and comes back to the start.
    script_keys(monkeypatch, [curses.KEY_DOWN, curses.KEY_DOWN, 10,
                              curses.KEY_DOWN, 10])
    assert on_screen(lambda s: dialogs.dropdown(s, items, 1, 2)) == \
        "new_ticket"
    script_keys(monkeypatch, [curses.KEY_UP, 10, curses.KEY_HOME, 10])
    assert on_screen(lambda s: dialogs.dropdown(s, items, 1, 2)) == \
        "new_ticket"
    # All greyed out: the cursor still shows and moves; nothing is chosen.
    greyed = [dict(item, disabled=True) for item in items]
    drawn.clear()
    script_keys(monkeypatch, [10, curses.KEY_DOWN, curses.KEY_END, " "])
    assert on_screen(lambda s: dialogs.dropdown(s, greyed, 1, 2)) is None
    assert ("~N~ew ticket...", "menuseldim") in drawn
    assert ("~O~pen", "menuseldim") in drawn
    assert ("~M~ove to...", "menuseldim") in drawn
    # Nothing but separators: nothing to stand on, nothing chosen.
    script_keys(monkeypatch, [curses.KEY_DOWN, 10])
    assert on_screen(lambda s: dialogs.dropdown(s, [{"sep": True}], 1, 2)) \
        is None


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


def test_the_help_says_what_yardarm_does_now():
    def entry(section, keys):
        for part in helptext.SECTIONS:
            if part.title == section:
                return dict(part.entries)[keys]
        raise KeyError(section)
    # Auto-approve: the project, and not only you, can put a ticket in Done.
    assert "Auto-approve tickets" in helptext.INTRO
    assert "auto-approve" in entry("The columns", "Done")
    # Quitting asks first.
    assert "once you say yes" in entry("Everywhere", "F10  Ctrl-C")
    # x and ! go where a ticket's work is while it is not Done.
    run = entry("Everywhere", "x")
    assert "not Done" in run and "worktree" in run
    assert "w in the dialog runs the workspace" in run
    shell = entry("Everywhere", "!")
    assert "where x runs" in shell and "worktree" in shell
    assert "Files view" in shell


@pytest.mark.parametrize("width", [40, 80, 200])
def test_help_layout_fits(width):
    for row in dialogs.help_layout(helptext.SECTIONS, width,
                                   helptext.INTRO)[0][2]:
        for offset, text, _ in row:
            assert offset + len(text) <= width
