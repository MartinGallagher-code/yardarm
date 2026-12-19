# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Martin J. Gallagher
"""Shared test harness: a real curses screen, scripted dialogs, a stub agent.

The rule is Meridian Commander's: only the *terminal*, the *blocking
dialogs* and the *agent program* are ever replaced.  Projects, tickets, the
engine and the files on disk stay real, so the assertions are about what
yardarm actually did.
"""

from __future__ import annotations

import curses
import fcntl
import json
import os
import pty
import struct
import subprocess
import sys
import termios
import time

import pytest

from yardarm import config, dialogs, model, textedit, theme

HERE = os.path.dirname(os.path.abspath(__file__))
STUB_AGENT = os.path.join(HERE, "stub_agent.py")


# ---------------------------------------------------------------------------
# A design document that clears every bar
# ---------------------------------------------------------------------------

def good_design() -> dict:
    """A design with every field filled to (just past) its bar."""
    design: dict = {}
    for spec in model.DESIGN_FIELDS:
        if spec.kind == "list":
            count = max(spec.min_items, 1)
            design[spec.key] = [
                (f"{spec.title} item {n}: "
                 + "detail " * (spec.item_chars // 6 + 2)).strip()
                for n in range(1, count + 1)]
        elif spec.key == "estimate":
            design[spec.key] = "M -- a few days of work, " + "x" * 30
        else:
            design[spec.key] = (f"{spec.title}: "
                                + "a sentence of substance. "
                                * (spec.min_chars // 20 + 2)).strip()
    return design


# ---------------------------------------------------------------------------
# The stub agent
# ---------------------------------------------------------------------------

def stub_profile(name: str = "stub") -> config.AgentProfile:
    """A profile that runs tests/stub_agent.py as the agent."""
    return config.AgentProfile(
        name=name,
        command=f"{sys.executable} {STUB_AGENT} {{stage}} {{last_message}} "
                f"{{mode_args}}",
        read_args="--read-only", write_args="--write")


class StubScript:
    """What the stub agent answers, stage by stage.

    Each stage has a queue of answers; the stub takes the first and the
    queue moves on.  When a stage's queue is empty the stub gives the good
    answer: a full design, DONE, PASS, two planned tickets.  An answer is a
    string -- the final message -- or a dict of ``final``, ``exit``,
    ``lines`` (printed as output first), ``sleep``, ``spawn`` and ``hold``
    (shell commands left running, detached or holding the output), and
    ``write`` (files to
    create in the working directory).
    """

    def __init__(self, directory: str) -> None:
        self.path = os.path.join(directory, "stub-script.json")
        self.queues: dict = {}
        self.matches: dict = {}
        self.save()

    def add(self, stage: str, *answers) -> "StubScript":
        self.queues.setdefault(stage, []).extend(answers)
        self.save()
        return self

    def match(self, stage: str, contains: str, answer) -> "StubScript":
        """Answer every run of ``stage`` whose prompt holds ``contains``
        with ``answer``, ahead of the queue and never used up: how runs
        going side by side are told apart."""
        self.matches.setdefault(stage, []).append(
            {"contains": contains, "answer": answer})
        self.save()
        return self

    def save(self) -> None:
        data = {"queues": self.queues, "match": self.matches,
                "design": good_design()}
        with open(self.path, "w", encoding="utf-8") as handle:
            json.dump(data, handle)

    def calls(self) -> list:
        """Every run the stub has made, oldest first: (stage, argv, cwd)."""
        log = self.path + ".calls"
        if not os.path.exists(log):
            return []
        with open(log, encoding="utf-8") as handle:
            return [json.loads(line) for line in handle if line.strip()]


# ---------------------------------------------------------------------------
# Waiting for threads
# ---------------------------------------------------------------------------

def wait_for(predicate, timeout: float = 20.0, what: str = "condition"):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        value = predicate()
        if value:
            return value
        time.sleep(0.02)
    raise AssertionError(f"timed out waiting for {what}")


# ---------------------------------------------------------------------------
# Screens
# ---------------------------------------------------------------------------

class StubScreen:
    """Enough of a curses window for code that asks its size and reads
    keys: ``keys`` are handed out one at a time, then "no key"."""

    def __init__(self, height: int = 30, width: int = 100,
                 keys=()) -> None:
        self.height, self.width = height, width
        self.keys = list(keys)

    def getmaxyx(self):
        return self.height, self.width

    def get_wch(self):
        if not self.keys:
            raise curses.error("no input")
        key = self.keys.pop(0)
        return chr(key) if isinstance(key, int) and key < 256 else key

    def __getattr__(self, name):
        return lambda *args, **kwargs: None


def _start_drain(fd: int) -> subprocess.Popen:
    """Read and discard what curses writes to the pty, in another process.

    Something must read the master end or curses' writes block once the
    pty's buffer fills.  It cannot be a thread of this process: CPython's
    _curses keeps the GIL while it writes, so a thread blocked writing holds
    the GIL that a reading thread needs to get back from select() -- a
    deadlock that came and went with the size of the picture.  ``cat``
    needs no GIL.
    """
    return subprocess.Popen(["cat"], stdin=fd, stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL)


def with_curses_screen(rows: int, cols: int, fn):
    """Run ``fn(stdscr)`` on a real curses screen ``rows`` x ``cols``."""
    master, slave = pty.openpty()
    fcntl.ioctl(slave, termios.TIOCSWINSZ,
                struct.pack("HHHH", rows, cols, 0, 0))
    drain = _start_drain(master)
    saved_out, saved_in = os.dup(1), os.dup(0)
    saved_term = os.environ.get("TERM")
    os.environ["TERM"] = "xterm-256color"
    os.dup2(slave, 1)
    os.dup2(slave, 0)
    started = False
    try:
        try:
            stdscr = curses.initscr()
        except curses.error as exc:
            pytest.skip(f"curses screen unavailable: {exc}")
        started = True
        curses.start_color()
        theme.init()
        curses.resizeterm(rows, cols)
        stdscr.erase()
        return fn(stdscr)
    finally:
        if started:
            curses.endwin()
        os.dup2(saved_out, 1)
        os.dup2(saved_in, 0)
        drain.kill()
        drain.wait()
        for fd in (saved_out, saved_in, slave, master):
            os.close(fd)
        if saved_term is None:
            os.environ.pop("TERM", None)
        else:
            os.environ["TERM"] = saved_term


def screen_text(stdscr) -> str:
    """What the screen shows, row by row."""
    height, width = stdscr.getmaxyx()
    rows = []
    for y in range(height):
        raw = stdscr.instr(y, 0, width * 4)
        rows.append(raw.decode("utf-8", "replace").rstrip())
    return "\n".join(rows)


# ---------------------------------------------------------------------------
# Scripted dialogs
# ---------------------------------------------------------------------------

class ScriptedDialogs:
    """Answers the blocking dialogs from queues, and records what they said.

    ``menu`` answers are indexes (or None), ``prompt`` answers strings (or
    None), ``confirm`` answers bools, ``edit`` answers the text editor's
    result.  A dialog asked with an empty queue fails the test: it was not
    expected.
    """

    def __init__(self, monkeypatch, menu=(), prompt=(), confirm=(),
                 edit=(), dropdown=()) -> None:
        self.menus = list(menu)
        self.prompts = list(prompt)
        self.confirms = list(confirm)
        self.edits = list(edit)
        self.dropdowns = list(dropdown)
        self.seen: list = []
        monkeypatch.setattr(dialogs, "menu", self._menu)
        monkeypatch.setattr(dialogs, "prompt", self._prompt)
        monkeypatch.setattr(dialogs, "confirm", self._confirm)
        monkeypatch.setattr(dialogs, "message", self._message)
        monkeypatch.setattr(dialogs, "help_screen", self._help)
        monkeypatch.setattr(dialogs, "dropdown", self._dropdown)
        monkeypatch.setattr(textedit, "edit_text", self._edit)

    def _dropdown(self, stdscr, items, y, x):
        self.seen.append(("dropdown", [dict(i) for i in items], x))
        return self._take(self.dropdowns, "drop-down", str(x))

    def _take(self, queue: list, kind: str, title: str):
        if not queue:
            raise AssertionError(f"unexpected {kind}: {title!r}")
        return queue.pop(0)

    def _menu(self, stdscr, title, options, keys=None, text="", start=0,
              on_move=None):
        self.seen.append(("menu", title, list(options), text))
        answer = self._take(self.menus, "menu", title)
        if on_move is not None:
            # The cursor visits every option on the way to the answer.
            for index in range(len(options)):
                on_move(index)
                if index == answer:
                    break
        return answer

    def _prompt(self, stdscr, title, label, default="", notes=None):
        self.seen.append(("prompt", title, label, default, list(notes or [])))
        answer = self._take(self.prompts, "prompt", title)
        return default if answer is ... else answer

    def _confirm(self, stdscr, title, text, default_yes=False):
        self.seen.append(("confirm", title, text))
        return self._take(self.confirms, "confirm", title)

    def _message(self, stdscr, title, text, error=False):
        self.seen.append(("message", title, text, error))

    def _help(self, stdscr, title, sections, intro=""):
        self.seen.append(("help", title, len(sections)))

    def _edit(self, stdscr, title, text="", hint="", tab="    "):
        self.seen.append(("edit", title, text))
        self.tabs = getattr(self, "tabs", []) + [tab]
        answer = self._take(self.edits, "editor", title)
        return text if answer is ... else answer

    def kinds(self) -> list:
        return [entry[0] for entry in self.seen]

    def messages(self) -> list:
        return [entry for entry in self.seen if entry[0] == "message"]


# ---------------------------------------------------------------------------
# Scripted keys for windows that read their own
# ---------------------------------------------------------------------------

class KeyScript:
    """A real curses window whose keys come from a script.

    Everything drawn goes to the real window, so the drawing is exercised;
    only the input is made up.  When the script runs out it answers Esc.
    """

    def __init__(self, win, keys) -> None:
        self._win = win
        self._keys = keys

    def get_wch(self):
        if not self._keys:
            return chr(27)
        key = self._keys.pop(0)
        if key == -1:
            raise curses.error("no input")
        if isinstance(key, str) or not 0 <= key < curses.KEY_MIN:
            return key
        return chr(key)

    def getch(self):
        return self._keys.pop(0) if self._keys else 27

    def __getattr__(self, name):
        return getattr(self._win, name)


def script_keys(monkeypatch, keys) -> list:
    """Make every window made from now on read ``keys`` (shared, in order).
    Returns the list of windows made."""
    real_newwin = curses.newwin
    queue = [ord(k) if isinstance(k, str) and len(k) == 1 and ord(k) < 256
             else k for k in keys]
    made: list = []

    def newwin(*args):
        window = KeyScript(real_newwin(*args), queue)
        made.append(window)
        return window

    monkeypatch.setattr(curses, "newwin", newwin)
    return made


def typed(text: str) -> list:
    return [ord(c) if ord(c) < 256 else c for c in text]
