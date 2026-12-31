# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Martin J. Gallagher
"""The application: the screen, its menu bar, its keys, and every action.

The layout is Meridian Commander's, and Turbo Vision's before it: a grey
menu bar along the top with the clock in the corner, a shaded blue desktop
with framed windows on it, a hint line, and the F-key bar along the bottom.
The desktop shows one view at a time -- the projects, a board, a ticket, a
log -- and Backspace walks back through them.

Every action has a name, and the menu bar, the F-keys and the letter keys
all reach it through :meth:`App.act`, so the menu is a map of the keys
rather than a place features hide.

The screen redraws twice a second whether or not a key is pressed, so the
board and the logs move as the engine works.  Nothing here waits on the
engine: it runs on threads of its own.
"""

from __future__ import annotations

import curses
import locale
import os
import re
import shlex
import signal
import subprocess
import sys
import threading
import time
from typing import Callable, Dict, List, Optional, Tuple

from . import (__version__, agy, branches, chat, config, dialogs, files, gemini,
               helptext, launch, localmodel, manual, model, models,
               ollamacloud, oldnames, runcheck, shipslog, textedit, theme,
               trials)
from .config import MAX_FAN_OUT, Settings
from .engine import Engine
from .model import Ticket
from .store import LOG_EVENT, InstanceLocked, Project, Workspace
from .util import plural, read_key, tokens, truncate, typed_char, wrap
from .views import (BoardView, FilesView, FileView, LogView, ProjectsView,
                    RunLogView, ScorecardView, TicketView, View, rule_text,
                    run_stage, suggestion_text)

#: How long getch() waits for a key before the screen is redrawn anyway.
POLL_MS = 500
#: Keys that only scroll or move the cursor.  Those already waiting are
#: handled together and drawn once (DB-036): a trackpad or a held key sends
#: them far faster than the screen can be drawn after each, and the backlog
#: made the screen look frozen at the bottom of a long ticket.
SCROLL_KEYS = frozenset((curses.KEY_UP, curses.KEY_DOWN, curses.KEY_PPAGE,
                         curses.KEY_NPAGE, ord("j"), ord("k")))
#: At most this many waiting keys are taken in one go.
DRAIN_LIMIT = 2000
#: How long curses waits after Esc for the rest of a key's sequence, in ms.
ESCDELAY_MS = 25
#: How long a message stays on the hint line before the hint comes back.
MESSAGE_SECONDS = 20.0

REQUIREMENTS_HINT = (
    "What the project is for and what it must do. Every design, build and "
    "test run reads this, so be specific: features, users, constraints, "
    "languages and frameworks, what is out of scope.")
CONVENTIONS_HINT = (
    "How the project is built: stack, run, test and lint commands, layout, "
    "style, what done means. Every agent run reads it; the requirements "
    "say what the project is for.")
DESCRIPTION_HINT = (
    "Say what you want and why. The design stage turns this into a full "
    "design document -- goals, technical design, acceptance criteria, test "
    "plan -- before anything is built.")
NOTE_HINT = ("A note is an instruction for the agent: it is included every "
             "time an agent works on this ticket.")
COMMENT_HINT = ("A comment joins the ticket's discussion. The agent reads the "
                "discussion the next time it works on the ticket.")
#: The shell a run command is given to.
RUN_SHELL = "/bin/sh"
#: The Agent dialog's last choice: an agent for each stage.
BY_STAGE = "\0by stage"
#: The stages that can have an agent of their own, in the dialog.
AGENT_STAGES = (model.STAGE_DESIGN, model.STAGE_DESIGN_REVIEW,
                model.STAGE_IMPLEMENT, model.STAGE_TEST, model.STAGE_REVIEW)


def stage_title(stage: str) -> str:
    """``Design review`` for ``design_review``."""
    return stage.replace("_", " ").capitalize()

# ---------------------------------------------------------------------------
# The menu bar
# ---------------------------------------------------------------------------

MENUS: List[dict] = [
    {"label": "≡", "name": "system", "items": [
        {"label": "~A~bout...", "name": "about"},
        {"sep": True},
        {"label": "~C~olours...", "name": "colours"},
        {"label": "~S~ettings file...", "name": "settings"},
        {"label": "~M~odels...", "name": "models"},
        {"label": "~O~llama cloud...", "name": "ollama_cloud"},
        {"label": "Google ~G~emini...", "name": "gemini"},
        {"label": "Antigravit~y~ (agy)...", "name": "agy"},
        {"label": "~L~ocal model...", "name": "local_model"},
    ]},
    {"label": "~P~roject", "name": "project", "items": [
        {"label": "~N~ew project...", "name": "new_project", "key": "F7"},
        {"label": "Open ~b~oard", "name": "board", "key": "Enter"},
        {"label": "~R~equirements...", "name": "requirements", "key": "F2"},
        {"label": "Conventions (AGENTS.~m~d)...", "name": "conventions",
         "key": "C"},
        {"label": "Activit~y~ log", "name": "log", "key": "l"},
        {"label": "~O~pen a file in its app...", "name": "open_file",
         "key": "W"},
        {"sep": True},
        {"label": "~S~tart processing", "name": "start", "key": "F5"},
        {"label": "~P~ause processing...", "name": "pause", "key": "F6"},
        {"label": "Res~t~art from current state", "name": "restart",
         "key": "R"},
        {"label": "Pl~a~n tickets from requirements", "name": "plan",
         "key": "P"},
        {"label": "Stop all ag~e~nts now...", "name": "stop_all", "key": "K"},
        {"sep": True},
        {"label": "R~u~n the project...", "name": "run", "key": "x"},
        {"label": "Run comman~d~...", "name": "run_command"},
        {"label": "Chec~k~ command...", "name": "check_command"},
        {"label": "S~h~ell in the workspace", "name": "shell", "key": "!"},
        {"label": "~F~iles", "name": "files", "key": "F"},
        {"sep": True},
        {"label": "A~g~ent...", "name": "agent"},
        {"label": "Paralle~l~ work...", "name": "parallel"},
        {"label": "Auto-appro~v~e tickets...", "name": "auto_approve"},
        {"label": "Design revie~w~", "name": "design_review"},
        {"label": "~C~ode review", "name": "code_review"},
        {"label": "Arch~i~ve or unarchive...", "name": "archive"},
        {"sep": True},
        {"label": "All pro~j~ects", "name": "projects"},
        {"label": "E~x~it", "name": "quit", "key": "F10"},
    ]},
    {"label": "~T~icket", "name": "ticket", "items": [
        {"label": "~N~ew ticket...", "name": "new_ticket", "key": "n"},
        {"label": "~O~pen", "name": "open_ticket", "key": "Enter"},
        {"label": "~E~dit title & description...", "name": "edit_ticket",
         "key": "e"},
        {"label": "Edit design ~f~ield...", "name": "design_field",
         "key": "f"},
        {"label": "Add no~t~e...", "name": "note", "key": "a"},
        {"label": "Add ~c~omment...", "name": "comment", "key": "c"},
        {"sep": True},
        {"label": "~M~ove to...", "name": "move", "key": "m"},
        {"label": "Move ~l~eft", "name": "left", "key": "<"},
        {"label": "Move ~r~ight", "name": "right", "key": ">"},
        {"label": "Mark ~d~one", "name": "done", "key": "d"},
        {"label": "~H~old or release", "name": "hold", "key": "h"},
        {"label": "Retr~y~ now", "name": "retry_now", "key": "y"},
        {"label": "Cancel tic~k~et...", "name": "cancel", "key": "X"},
        {"label": "~P~riority...", "name": "priority", "key": "+/-"},
        {"label": "Comple~x~ity...", "name": "complexity"},
        {"label": "Redesi~g~n...", "name": "redesign", "key": "D"},
        {"label": "Sea tr~i~als...", "name": "trials"},
        {"sep": True},
        {"label": "~S~hell in its files", "name": "ticket_shell",
         "key": "!"},
        {"label": "Run o~u~tput...", "name": "output", "key": "o"},
        {"label": "Ticket ~a~ctivity", "name": "ticket_log"},
    ]},
    {"label": "~V~iew", "name": "view", "items": [
        {"label": "~P~rojects", "name": "projects"},
        {"label": "~B~oard", "name": "board"},
        {"label": "Activity ~l~og", "name": "log", "key": "l"},
        {"label": "~F~iles", "name": "files", "key": "F"},
        {"label": "~S~corecard of models", "name": "scorecard"},
        {"label": "S~h~ip's log...", "name": "shipslog"},
        {"sep": True},
        {"label": "~E~vents only", "name": "events_only", "key": "v"},
        {"label": "~A~rchived projects too", "name": "show_archived",
         "key": "H"},
        {"label": "~C~olours...", "name": "colours"},
        {"sep": True},
        {"label": "As~k~ about this...", "name": "ask", "key": "i"},
    ]},
    {"label": "~M~anual", "name": "manual", "items": [
        {"label": "~S~tart a manual...", "name": "manual_start"},
        {"label": "~C~hoose motif...", "name": "manual_motif"},
        {"label": "Su~g~gest motifs...", "name": "manual_suggest"},
        {"sep": True},
        {"label": "~B~uild the book", "name": "manual_build"},
        {"label": "Chec~k~ the manual", "name": "manual_check"},
        {"label": "~U~pdate it all against the code", "name": "manual_refresh"},
    ]},
    {"label": "~H~elp", "name": "help", "items": [
        {"label": "~C~ontents", "name": "help", "key": "F1"},
        {"sep": True},
        {"label": "~A~bout...", "name": "about"},
    ]},
]

#: Actions that need a project, and those that need a ticket.
NEEDS_PROJECT = {"board", "requirements", "conventions", "log", "start", "pause", "restart",
                 "plan", "agent", "parallel", "new_ticket", "manual_start",
                 "manual_motif", "manual_suggest", "manual_build",
                 "manual_check", "manual_refresh", "open_file", "run",
                 "run_command", "check_command", "shell", "files",
                 "view_file", "edit_file", "auto_approve", "archive",
                 "code_review", "design_review", "shipslog"}
NEEDS_TICKET = {"open_ticket", "edit_ticket", "design_field", "note",
                "comment", "move", "left", "right", "done", "priority",
                "priority_up", "priority_down", "redesign", "output",
                "ticket_log", "hold", "cancel", "retry_now", "complexity", "ticket_shell",
                "trials"}

#: What each F-key does, per view.
FKEYS: Dict[str, Dict[int, str]] = {
    "projects": {1: "help", 2: "requirements", 3: "board", 4: "log",
                 5: "start", 6: "pause", 7: "new_project", 8: "restart",
                 9: "plan", 10: "quit"},
    "board": {1: "help", 2: "requirements", 3: "open_ticket",
              4: "edit_ticket", 5: "start", 6: "pause", 7: "new_ticket",
              8: "move", 9: "done", 10: "quit"},
    "ticket": {1: "help", 2: "requirements", 3: "output", 4: "edit_ticket",
               5: "design_field", 6: "note", 7: "comment", 8: "move",
               9: "done", 10: "quit"},
    "log": {1: "help", 2: "requirements", 3: "board", 4: "events_only",
            5: "start", 6: "pause", 8: "restart", 9: "plan", 10: "quit"},
    "runlog": {1: "help", 10: "quit"},
    "scorecard": {1: "help", 10: "quit"},
    "files": {1: "help", 2: "requirements", 3: "view_file", 4: "edit_file",
              5: "start", 6: "pause", 8: "shell", 9: "run", 10: "quit"},
    "file": {1: "help", 4: "edit_file", 8: "shell", 10: "quit"},
}

#: What each letter does, wherever the view has not used it itself.
LETTERS: Dict[str, str] = {
    "n": "new", "r": "requirements", "s": "start", "p": "pause",
    "R": "restart", "P": "plan", "l": "log", "e": "edit_ticket",
    "f": "design_field", "a": "note", "c": "comment", "m": "move",
    "<": "left", ",": "left", ">": "right", ".": "right", "d": "done",
    "+": "priority_up", "=": "priority_up", "-": "priority_down",
    "D": "redesign", "o": "output", "v": "events_only", "?": "help",
    "b": "board", "W": "open_file", "x": "run", "!": "shell", "F": "files",
    "K": "stop_all", "h": "hold", "X": "cancel", "C": "conventions",
    "y": "retry_now",
    "i": "ask",
}


def menu_layout(menus: Optional[List[dict]] = None) -> List[tuple]:
    """Where each menu's caption sits on the bar: (start column, width)."""
    spans = []
    col = 1
    for entry in MENUS if menus is None else menus:
        width = len(theme.strip_hotkey(entry["label"])) + 2
        spans.append((col, width))
        col += width
    return spans


#: What W offers to open: documents, pages and pictures, newest first.
OPENABLE = (".pdf", ".html", ".htm", ".epub", ".svg", ".png", ".jpg",
            ".jpeg", ".gif", ".webp", ".md", ".txt", ".csv", ".docx",
            ".xlsx", ".pptx", ".odt")
#: Folders W never looks in.
SKIP_DIRS = {".git", "node_modules", "__pycache__", ".venv", "venv",
             ".tox", ".mypy_cache", ".pytest_cache", "worktrees"}
#: The most files W lists.
OPEN_LIMIT = 200


def openable_files(root: str) -> List[str]:
    """The documents, pages and pictures under ``root``, newest first."""
    out = []
    for folder, dirs, names in os.walk(root):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS
                   and not d.startswith(".")]
        for name in names:
            if name.lower().endswith(OPENABLE):
                path = os.path.join(folder, name)
                try:
                    out.append((os.path.getmtime(path), path))
                except OSError:
                    continue
        if len(out) > OPEN_LIMIT * 5:
            break
    return [path for _, path in sorted(out, reverse=True)]


class App:
    """The screen and everything a person can do from it."""

    def __init__(self, stdscr, workspace: Workspace, engine: Engine,
                 settings: Settings) -> None:
        self.stdscr = stdscr
        self.ws = workspace
        self.engine = engine
        self.settings = settings
        self.views: List[View] = [ProjectsView()]
        self.running = True
        self.events_only = False
        #: Whether the projects screen lists archived projects too.
        self.show_archived = False
        #: When the questions last offered for each project were asked, so
        #: each set opens by itself once (DB-024); and when yardarm opened.
        self.offered: Dict[str, float] = {}
        self.opened = time.time()
        self.message = ""
        self.message_at = 0.0
        self._open_menu: Optional[int] = None
        #: A key read while draining scroll keys that was not one of them,
        #: handled next as if it had just been typed.
        self._pending: Optional[int | str] = None
        #: The side conversations opened since yardarm started, by where
        #: each is kept, so an answer still coming is not lost (DB-041).
        self.chats: Dict[str, chat.Conversation] = {}
        #: The Ollama cloud setup's check, going on a thread of its own.
        self.cloud_setup: Optional[threading.Thread] = None

    # -- helpers ---------------------------------------------------------------
    @property
    def view(self) -> View:
        return self.views[-1]

    def project(self) -> Optional[Project]:
        return self.view.current_project(self)

    def ticket(self) -> Optional[Ticket]:
        return self.view.current_ticket(self)

    def say(self, text: str) -> None:
        self.message = text
        self.message_at = time.time()

    def _board(self) -> Optional[BoardView]:
        for view in reversed(self.views):
            if isinstance(view, BoardView):
                return view
        return None

    # -- drawing ---------------------------------------------------------------
    def draw(self) -> None:
        stdscr = self.stdscr
        stdscr.erase()
        height, width = stdscr.getmaxyx()
        if height < 10 or width < 40:
            theme.paint(stdscr, 0, 0, "Terminal too small for yardarm",
                        "panel", width)
            stdscr.noutrefresh()
            curses.doupdate()
            return
        for row in range(1, height - 2):
            theme.fill(stdscr, row, 0, width, "desktop", theme.glyph("shade"))
        self._draw_menu_bar(width)
        with self.ws.lock:
            try:
                self.view.draw(self, stdscr, 1, 0, height - 3, width)
            except curses.error:
                pass
            status = self.engine.status()
        self._draw_hint(height - 2, width, status)
        self._draw_keybar(height - 1, width)
        stdscr.noutrefresh()
        curses.doupdate()

    def _draw_menu_bar(self, width: int) -> None:
        stdscr = self.stdscr
        theme.fill(stdscr, 0, 0, width, "menu")
        menus = self.menus()
        for index, ((start, span), entry) in enumerate(
                zip(menu_layout(menus), menus)):
            if start + span > width:
                break
            selected = index == self._open_menu
            role = "menusel" if selected else "menu"
            hot = "menuselhot" if selected else "menuhot"
            theme.fill(stdscr, 0, start, span, role)
            theme.paint_caption(stdscr, 0, start + 1, entry["label"], role,
                                hot)
        clock = time.strftime("%H:%M")
        title = f"yardarm {__version__}"
        if width > 60:
            theme.paint(stdscr, 0, width - len(clock) - len(title) - 5,
                        title, "menudim")
        theme.paint(stdscr, 0, width - len(clock) - 2, clock, "clock")

    def _draw_hint(self, y: int, width: int, status: str) -> None:
        text = self.message
        if not text or time.time() - self.message_at > MESSAGE_SECONDS:
            text = self.view.hint(self)
        right = width - len(status) - 2
        theme.paint(self.stdscr, y, max(1, right), status, "hintkey")
        room = max(0, right - 3)
        if len(text) > room:
            # Whole hints only: cut where two spaces part them, if any do.
            cut = text.rfind("  ", 0, room + 1)
            text = text[:cut] if cut > 0 else text[:room]
        theme.paint(self.stdscr, y, 1, text, "hint")

    def _draw_keybar(self, y: int, width: int) -> None:
        keys = self.view.keybar(self)
        theme.fill(self.stdscr, y, 0, width, "keybar")
        if not keys:
            return
        seg = max(1, width // len(keys))
        x = 0
        for num, label in keys:
            if x >= width:
                break
            room = max(0, seg - len(num))
            theme.paint(self.stdscr, y, x, num, "keybarkey")
            theme.paint(self.stdscr, y, x + len(num),
                        label.ljust(room)[:room], "keybar")
            x += seg

    # -- the loop --------------------------------------------------------------
    def run(self) -> None:
        try:
            curses.curs_set(0)
        except curses.error:
            pass
        while self.running:
            self.stdscr.timeout(POLL_MS)
            self.draw()
            self.offer_questions()
            key = self.next_key()
            if key == -1:
                continue
            self.handle_key(key)
            if key in SCROLL_KEYS:
                self.drain_scrolling()

    def next_key(self):
        """The key held back by :meth:`drain_scrolling`, else the next one
        typed (-1 when the wait times out)."""
        if self._pending is not None:
            key, self._pending = self._pending, None
            return key
        return read_key(self.stdscr)

    def drain_scrolling(self) -> None:
        """Handle the scroll keys already waiting, without drawing between
        them, so a flood of them (a trackpad's momentum, a held arrow) is
        over at once and the next key answers at once.  The first other key
        is kept for :meth:`next_key`, so nothing is lost or reordered."""
        self.stdscr.timeout(0)
        try:
            for _ in range(DRAIN_LIMIT):
                key = read_key(self.stdscr)
                if key == -1:
                    return
                if key not in SCROLL_KEYS:
                    self._pending = key
                    return
                self.handle_key(key)
        finally:
            self.stdscr.timeout(POLL_MS)

    def handle_key(self, key) -> None:
        if key == curses.KEY_RESIZE:
            return
        if key == 27:
            self._menu_key()
            return
        if key == 3:                                      # Ctrl-C
            self.act("quit")
            return
        if isinstance(key, int) and curses.KEY_F1 <= key <= curses.KEY_F10:
            action = FKEYS.get(self.view.name, {}).get(key - curses.KEY_F1 + 1)
            if action:
                self.act(action)
            return
        if key in (curses.KEY_BACKSPACE, 127, 8):
            self.act("back")
            return
        if self.view.handle_key(self, key):
            return
        if key == getattr(curses, "KEY_SLEFT", -2):
            self.act("left")
            return
        if key == getattr(curses, "KEY_SRIGHT", -2):
            self.act("right")
            return
        char = typed_char(key)
        if char == "q":
            self.act("back")
            return
        if char and char in LETTERS:
            self.act(LETTERS[char])

    def menus(self) -> List[dict]:
        """The menus on the bar for the screen showing: the Ticket menu only
        on the board, where a ticket is chosen (DB-040)."""
        return [entry for entry in MENUS
                if entry["name"] != "ticket" or self.view.name == "board"]

    def _menu_key(self) -> None:
        """Esc opens the menu bar; Esc then a letter is Alt+letter."""
        following = self._peek_key()
        menus = self.menus()
        names = [entry["name"] for entry in menus]
        if following == -1:
            self.open_menu(
                0 if len(self.views) == 1 else names.index("ticket")
                if "ticket" in names and self.ticket()
                else names.index("project"))
            return
        if isinstance(following, int) and 32 <= following < 127:
            letter = chr(following).lower()
            for index, entry in enumerate(menus):
                if theme.hotkey_letter(entry["label"]) == letter:
                    self.open_menu(index)
                    return

    def _peek_key(self):
        try:
            self.stdscr.timeout(40)
            return read_key(self.stdscr)
        except curses.error:
            return -1
        finally:
            self.stdscr.timeout(POLL_MS)

    def _menu_items(self, index: int) -> List[dict]:
        project = self.project()
        ticket = self.ticket()
        items = []
        for item in self.menus()[index]["items"]:
            entry = dict(item)
            name = entry.get("name", "")
            if name in NEEDS_PROJECT and project is None:
                entry["disabled"] = True
            if name in NEEDS_TICKET and ticket is None:
                entry["disabled"] = True
            if name == "done" and (ticket is None
                                   or ticket.column != model.REVIEW):
                entry["disabled"] = True
            if name == "events_only":
                entry["checked"] = self.events_only
            if name == "show_archived":
                entry["checked"] = self.show_archived
            if name == "archive" and project is not None:
                entry["checked"] = project.archived
            if name == "start" and project is not None:
                entry["checked"] = project.state == model.RUNNING
            if name == "auto_approve" and project is not None:
                entry["checked"] = project.auto_approve
            if name == "code_review" and project is not None:
                entry["checked"] = self.engine.review_on(project)
            if name == "design_review" and project is not None:
                entry["checked"] = self.engine.design_review_on(project)
            if name == "hold" and ticket is not None:
                entry["checked"] = ticket.held
            if name == "cancel" and ticket is not None \
                    and ticket.column in model.FINISHED_COLUMNS:
                entry["disabled"] = True
            items.append(entry)
        return items

    def open_menu(self, index: int) -> None:
        menus = self.menus()
        spans = menu_layout(menus)
        chosen = None
        while True:
            index %= len(menus)
            self._open_menu = index
            self.draw()
            chosen = dialogs.dropdown(self.stdscr, self._menu_items(index), 1,
                                      spans[index][0])
            if chosen == dialogs.PREVIOUS_MENU:
                index -= 1
                continue
            if chosen == dialogs.NEXT_MENU:
                index += 1
                continue
            break
        self._open_menu = None
        if chosen:
            self.act(chosen)

    # -- actions ---------------------------------------------------------------
    def actions(self) -> Dict[str, Callable[[], None]]:
        return {
            "about": self.a_about, "colours": self.a_colours,
            "settings": self.a_settings, "help": self.a_help,
            "ollama_cloud": self.a_ollama_cloud, "ask": self.a_ask,
            "scorecard": self.a_scorecard, "shipslog": self.a_shipslog,
            "scorecard_use": self.a_scorecard_use,
            "models": self.a_models, "complexity": self.a_complexity,
            "gemini": self.a_gemini,
            "agy": self.a_agy,
            "local_model": self.a_local_model,
            "quit": self.a_quit, "back": self.a_back,
            "projects": self.a_projects, "new": self.a_new,
            "new_project": self.a_new_project, "board": self.a_board,
            "requirements": self.a_requirements, "log": self.a_log,
            "start": self.a_start, "pause": self.a_pause,
            "restart": self.a_restart, "plan": self.a_plan,
            "agent": self.a_agent, "parallel": self.a_parallel,
            "auto_approve": self.a_auto_approve,
            "new_ticket": self.a_new_ticket,
            "open_ticket": self.a_open_ticket,
            "edit_ticket": self.a_edit_ticket,
            "design_field": self.a_design_field, "note": self.a_note,
            "comment": self.a_comment, "move": self.a_move,
            "left": lambda: self.a_shift(-1),
            "right": lambda: self.a_shift(1),
            "done": self.a_done, "priority": self.a_priority,
            "priority_up": lambda: self.a_bump(-1),
            "priority_down": lambda: self.a_bump(1),
            "redesign": self.a_redesign, "output": self.a_output,
            "hold": self.a_hold, "cancel": self.a_cancel,
            "retry_now": self.a_retry_now,
            "ticket_log": self.a_ticket_log, "trials": self.a_trials,
            "stop_all": self.a_stop_all,
            "events_only": self.a_events_only,
            "manual_start": self.a_manual_start,
            "manual_motif": self.a_manual_motif,
            "manual_suggest": self.a_manual_suggest,
            "manual_build": self.a_manual_build,
            "manual_check": self.a_manual_check,
            "manual_refresh": self.a_manual_refresh,
            "open_file": self.a_open_file,
            "run": self.a_run, "run_command": self.a_run_command,
            "check_command": self.a_check_command,
            "conventions": self.a_conventions,
            "archive": self.a_archive, "show_archived": self.a_show_archived,
            "code_review": self.a_code_review,
            "design_review": self.a_design_review,
            "shell": self.a_shell, "files": self.a_files,
            "ticket_shell": self.a_ticket_shell,
            "view_file": self.a_view_file, "edit_file": self.a_edit_file,
        }

    def act(self, name: str) -> None:
        """Run a named action, refusing politely when it has nothing to act
        on, and showing -- not crashing on -- anything that goes wrong."""
        handler = self.actions().get(name)
        if handler is None:
            return
        if name in NEEDS_PROJECT and self.project() is None:
            self.say("Choose a project first (n creates one).")
            return
        if name in NEEDS_TICKET and self.ticket() is None:
            self.say("No ticket here: choose one on the board.")
            return
        try:
            handler()
        except Exception as exc:                  # pragma: no cover - guard
            dialogs.message(self.stdscr, "Something went wrong",
                            f"{name}: {exc!r}", error=True)

    # -- navigation ------------------------------------------------------------
    def a_back(self) -> None:
        if self.view.back(self):
            return
        if len(self.views) <= 1:
            return
        gone = self.views.pop()
        board = self.view if isinstance(self.view, BoardView) else None
        ticket = gone.current_ticket(self)
        if board is not None and ticket is not None:
            with self.ws.lock:
                board.select(ticket.id)

    def a_projects(self) -> None:
        project = self.project()
        del self.views[1:]
        if project is not None:
            self.views[0].select(self, project)  # type: ignore[attr-defined]

    def a_board(self) -> None:
        project = self.project()
        assert project is not None
        for index, view in enumerate(self.views):
            if isinstance(view, BoardView) and view.project is project:
                ticket = self.ticket()
                del self.views[index + 1:]
                if ticket is not None:
                    view.select(ticket.id)
                return
        self.views[0].select(self, project)  # type: ignore[attr-defined]
        del self.views[1:]
        self.views.append(BoardView(project))

    def a_open_ticket(self) -> None:
        project, ticket = self.project(), self.ticket()
        assert project is not None and ticket is not None
        if isinstance(self.view, TicketView):
            return
        self.views.append(TicketView(project, ticket.id))

    def a_log(self) -> None:
        project = self.project()
        assert project is not None
        if isinstance(self.view, LogView):
            return
        self.views.append(LogView(project))

    def a_ticket_log(self) -> None:
        project, ticket = self.project(), self.ticket()
        assert project is not None and ticket is not None
        self.views.append(LogView(project, ticket.id))

    def a_archive(self) -> None:
        """Hide the project from the projects screen, or bring it back."""
        project = self.project()
        assert project is not None
        if project.archived:
            with self.ws.lock:
                project.set_archived(False)
            self.say(f"{project.name} is back on the projects screen.")
            return
        notes = [f"{project.name} goes from the projects screen. Nothing "
                 f"is deleted or changed: its files, tickets and settings "
                 f"stay as they are."]
        if project.state == model.RUNNING:
            notes.append("It is running, and goes on working while it is "
                         "hidden; p pauses it first.")
        notes.append("H (View > Archived projects too) lists archived "
                     "projects, and a there brings one back.")
        if not dialogs.confirm(self.stdscr, f"Archive {project.name}?",
                               " ".join(notes)):
            return
        with self.ws.lock:
            project.set_archived(True)
        if not self.show_archived:
            # Its board and pages go with it: back to the projects screen.
            while len(self.views) > 1 and not isinstance(self.view,
                                                         ProjectsView):
                self.views.pop()
        self.say(f"{project.name} is archived. H shows archived projects.")

    def a_code_review(self) -> None:
        """Turn the project's code review off, or back on."""
        project = self.project()
        assert project is not None
        with self.ws.lock:
            on = not self.engine.review_on(project)
            # Back to following the settings when that is what it asks for.
            project.review = None if on == self.settings.review else on
            project.save()
            project.log("", LOG_EVENT, "Code review " + ("on" if on
                                                          else "off"))
        self.say(f"{project.name}: code review on. A ticket that passes "
                 f"testing has its diff reviewed before Review." if on else
                 f"{project.name}: code review off. A ticket that passes "
                 f"testing goes straight to Review.")

    def a_design_review(self) -> None:
        """Turn the project's design review off, or back on (DB-042)."""
        project = self.project()
        assert project is not None
        with self.ws.lock:
            on = not self.engine.design_review_on(project)
            # Back to following the settings when that is what it asks for.
            project.design_review = None if on == self.settings.design_review \
                else on
            project.save()
            project.log("", LOG_EVENT, "Design review " + ("on" if on
                                                            else "off"))
        self.engine.wake()
        self.say(f"{project.name}: design review on. A design that clears "
                 f"its bars is reviewed before it is built." if on else
                 f"{project.name}: design review off. A design that clears "
                 f"its bars is built as it is.")

    def a_show_archived(self) -> None:
        self.show_archived = not self.show_archived
        hidden = sum(1 for p in self.ws.projects.values() if p.archived)
        if self.show_archived:
            self.say(f"Archived projects shown ({hidden}); a on one brings "
                     f"it back." if hidden else
                     "No project is archived. a archives the one selected.")
        else:
            self.say("Archived projects hidden.")

    def a_events_only(self) -> None:
        self.events_only = not self.events_only
        self.say("Activity: events only" if self.events_only else
                 "Activity: everything, agents' output included")

    def a_new(self) -> None:
        if isinstance(self.view, ProjectsView):
            self.act("new_project")
        else:
            self.act("new_ticket")

    # -- long text ---------------------------------------------------------------
    def _external_editor(self) -> List[str]:
        command = self.settings.editor.strip()
        if not command:
            return []
        if command in ("$EDITOR", "$VISUAL"):
            command = os.environ.get("VISUAL") or os.environ.get("EDITOR") \
                or ""
        try:
            return shlex.split(command)
        except ValueError:
            return []

    def _run_editor(self, argv: List[str], path: str) -> bool:
        code, error = self.outside(argv + [path])
        if error:
            dialogs.message(self.stdscr, "Editor",
                            f"Could not run {argv[0]}: {error}", error=True)
        return not error

    def outside(self, argv: List[str], cwd: Optional[str] = None,
                env: Optional[Dict[str, str]] = None, banner: str = "",
                pause: bool = False) -> Tuple[Optional[int], str]:
        """Run a program on the terminal itself, the screen put away until
        it ends: (its exit status, or None; why it could not start, or "").

        Ctrl-C and Ctrl-\\ reach the program and not yardarm: while it runs
        they are caught here by handlers that do nothing, and a caught
        signal -- unlike an ignored one -- is back to its default in the
        program.  The engine goes on working meanwhile, on its own threads.
        ``pause`` waits for Enter afterwards, so the last of the program's
        output can be read before the screen comes back.
        """
        curses.def_prog_mode()
        curses.endwin()
        saved = {}
        for sig in (signal.SIGINT, signal.SIGQUIT):
            try:
                saved[sig] = signal.signal(sig, _held)
            except (ValueError, OSError):        # not the main thread
                pass
        code: Optional[int] = None
        error = ""
        try:
            if banner:
                print(banner, flush=True)
            try:
                code = subprocess.call(argv, cwd=cwd, env=env)
            except OSError as exc:
                error = exc.strerror or str(exc)
            if pause:
                said = (f"could not start: {error}" if error else
                        f"exit status {code}")
                print(f"\n[yardarm: {said}. Press Enter to go back to "
                      f"yardarm.]", flush=True)
                self.wait_for_enter()
        finally:
            for sig, handler in saved.items():
                if handler is not None:
                    signal.signal(sig, handler)
            curses.reset_prog_mode()
            self.stdscr.refresh()
            try:
                curses.curs_set(0)
            except curses.error:
                pass
        return code, error

    @staticmethod
    def wait_for_enter() -> None:
        """Read the terminal until Enter, or until there is nothing to read."""
        while True:
            try:
                chunk = os.read(0, 256)
            except OSError:
                return
            if not chunk or b"\n" in chunk or b"\r" in chunk:
                return

    def edit_file(self, title: str, path: str, hint: str) -> Optional[str]:
        """Edit a whole file: in the outside editor when one is set, else in
        the built-in one.  The new text, or None when nothing was saved."""
        try:
            with open(path, encoding="utf-8") as handle:
                before = handle.read()
        except OSError:
            before = ""
        argv = self._external_editor()
        if argv:
            if not self._run_editor(argv, path):
                return None
            try:
                with open(path, encoding="utf-8") as handle:
                    after = handle.read()
            except OSError:
                return None
            return after if after != before else None
        text = textedit.edit_text(self.stdscr, title, before, hint)
        return text if text is not None and text != before else None

    # -- the system menu -----------------------------------------------------------
    # -- opening files in their own applications ------------------------------
    def opener(self) -> List[str]:
        """The command that opens a file in its application."""
        configured = self.settings.opener or os.environ.get(
            "YARDARM_OPENER", os.environ.get("DROPBUILD_OPENER", ""))
        if configured:
            return shlex.split(os.path.expandvars(configured))
        return ["open"] if sys.platform == "darwin" else ["xdg-open"]

    def open_path(self, path: str) -> bool:
        """Open ``path`` with its application, in the background; whether it
        could be started."""
        argv = self.opener() + [path]
        try:
            subprocess.Popen(argv, stdin=subprocess.DEVNULL,
                             stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL,
                             start_new_session=True, close_fds=True)
        except OSError as exc:
            dialogs.message(self.stdscr, "Open a file",
                            f"Could not run {argv[0]}: {exc.strerror or exc}"
                            f"\n\nSet [ui] opener in the settings file to "
                            f"the program that should open files.",
                            error=True)
            return False
        self.say(f"Opening {os.path.basename(path)} with "
                 f"{os.path.basename(argv[0])}.")
        return True

    def a_open_file(self) -> None:
        project = self.project()
        assert project is not None
        ticket = self.ticket()
        places = []
        if ticket is not None and os.path.isdir(
                project.worktree_dir(ticket.id)):
            places.append((f"{ticket.id}: ", project.worktree_dir(ticket.id)))
        places += [("build: ", project.builds_dir),
                   ("", project.workspace_dir)]
        found: List[tuple] = []
        seen = set()
        for prefix, root in places:
            for path in openable_files(root):
                real = os.path.realpath(path)
                if real in seen:
                    continue
                seen.add(real)
                found.append((prefix + os.path.relpath(path, root), path))
        if not found:
            self.say("No documents, pictures or pages in this project yet "
                     "(Manual > Build the book makes one).")
            return
        found = found[:OPEN_LIMIT]
        choice = dialogs.menu(
            self.stdscr, "Open a file in its app",
            [truncate(label, 70) for label, _ in found],
            text=f"Opened with {' '.join(self.opener())}; newest first.")
        if choice is not None:
            self.open_path(found[choice][1])

    def a_about(self) -> None:
        dialogs.message(self.stdscr, "About yardarm", "\n".join([
            f"yardarm {__version__}",
            "Runs coding agents in the background against your projects'",
            "tickets, toward their requirements.",
            "",
            f"Projects:  {self.ws.root}",
            f"Agent:     {self.settings.agent}",
            f"Settings:  {config.config_path()}",
            "",
            "License: GPL-3.0-or-later. The look is Meridian Commander's.",
        ]))

    def a_help(self) -> None:
        dialogs.help_screen(self.stdscr, "yardarm help", helptext.SECTIONS,
                            helptext.INTRO)

    def apply_scheme(self, name: str) -> str:
        """Put a colour scheme in force, with the settings' recolourings,
        and say what was wrong with any of them; the name used."""
        used = theme.init(name, exact=self.settings.exact_colours,
                          overrides=self.settings.colours_for(name))
        if theme.problems:
            self.say(f"[colours] in the settings: {theme.problems[0]}"
                     + (f" (and {len(theme.problems) - 1} more)"
                        if len(theme.problems) > 1 else ""))
        return used

    def a_colours(self) -> None:
        names = theme.names()
        before = theme.current
        start = names.index(before) if before in names else 0
        width = max(len(n) for n in names)
        labels = [f"{n:<{width}}  {theme.DESCRIPTIONS.get(n, '')}"
                  for n in names]

        def preview(index: int) -> None:
            self.apply_scheme(names[index])
            try:
                self.draw()
            except curses.error:          # a resize, say: the next draw will do
                pass

        choice = dialogs.menu(
            self.stdscr, "Colours", labels, start=start, on_move=preview,
            text="Moving through the list shows each scheme behind it.\n"
                 "Enter keeps one; Esc goes back to the one you had.\n"
                 "Any part can be recoloured: ≡ > Settings file, [colours].")
        if choice is None:
            self.settings.scheme = self.apply_scheme(before)
            return
        self.settings.scheme = self.apply_scheme(names[choice])
        config.save_value("ui", "scheme", self.settings.scheme)
        if not theme.problems:
            self.say(f"Colour scheme: {self.settings.scheme}"
                     + ("" if theme.exact() or not theme.in_colour() else
                        " (in the terminal's own colours: it has fewer "
                        "than 256)"))

    def a_settings(self) -> None:
        path = config.ensure_config()
        text = self.edit_file("Settings", path,
                              "yardarm's settings. Changes to agents and "
                              "limits apply to the next run; a new projects "
                              "root needs a restart of yardarm.")
        if text is None:
            return
        if not self._external_editor():
            with open(path, "w", encoding="utf-8") as handle:
                handle.write(text)
        root_changed = self.reload_settings()
        self.settings.scheme = self.apply_scheme(self.settings.scheme)
        if theme.problems:
            return
        self.say("Settings reloaded" + (" (the new projects root takes "
                                         "effect when yardarm restarts)"
                                         if root_changed else ""))

    def reload_settings(self) -> bool:
        """Read the settings file again; the next runs use what it says.
        True when it names another projects root, which waits for a
        restart."""
        fresh = config.load()
        root_changed = fresh.root_path != self.settings.root_path
        with self.ws.lock:
            root = self.settings.root
            self.settings.__dict__.update(fresh.__dict__)
            self.settings.root = root
        return root_changed

    def chat_target(self) -> chat.Target:
        """What a side conversation opened now is about: the run being
        watched, the ticket, the project, or yardarm on the projects
        screen."""
        view = self.view
        project = self.project()
        if isinstance(view, RunLogView):
            return chat.run_target(view.project, view.ticket_id, view.path,
                                   view.title)
        if project is None or isinstance(view, ProjectsView):
            return chat.app_target(self.ws.root)
        ticket = self.ticket() if isinstance(view, (TicketView, LogView)) \
            else None
        if isinstance(view, LogView) and not view.pane.ticket:
            ticket = None
        if ticket is not None:
            return chat.ticket_target(project, ticket.id)
        return chat.project_target(project)

    def a_ask(self) -> None:
        """A side conversation about what is on the screen (DB-041)."""
        target = self.chat_target()
        conversation = self.chats.get(target.path)
        if conversation is None:
            conversation = self._conversation(target)
            self.chats[target.path] = conversation
        dot = theme.glyph("dot")
        intro = {
            chat.KIND_RUN: (
                "Ask this run anything: what it is doing, why, what it found."
                + (" The answer comes from a copy of the run's own Claude "
                   "Code session, which knows all it has done so far; the "
                   "run itself carries on untouched."
                   if conversation.profile.output == "claude-stream-json"
                   else " The answer comes from its agent, shown the run's "
                        "task and output; the run carries on untouched.")),
            chat.KIND_TICKET: "Ask about this ticket: its design, its "
                              "runs, why it is where it is.",
            chat.KIND_PROJECT: "Ask about this project: its board, its "
                               "requirements, what its agents are doing.",
            chat.KIND_APP: "Ask about yardarm and every project in it: what "
                           "is running, what is stuck, what needs you.",
        }[target.kind] + (" The agent can read the files but changes "
                          "nothing. Type a question and press Enter.")
        dialogs.chat(self.stdscr, f"Ask {dot} {target.title}", conversation,
                     intro)
        if conversation.busy:
            self.say("The answer is still coming; i opens the conversation "
                     "again.")

    def _conversation(self, target: chat.Target) -> chat.Conversation:
        project = target.project
        root = self.ws.root
        if target.kind == chat.KIND_APP or project is None:
            return chat.Conversation(
                target, self.settings, root, self.settings.profile(None),
                root, about=lambda: self._about(target))
        name = target.run.get("agent") if target.run else ""
        profile = self.settings.profiles.get(name or "") \
            or self.settings.profile(project.agent)
        cwd = project.workspace_dir
        if target.ticket_id and \
                os.path.isdir(project.worktree_dir(target.ticket_id)):
            cwd = project.worktree_dir(target.ticket_id)
        if not os.path.isdir(cwd):
            cwd = project.path
        return chat.Conversation(target, self.settings, root, profile, cwd,
                                 about=lambda: self._about(target))

    def _about(self, target: chat.Target) -> str:
        """What the screen shows about ``target``, read under the lock."""
        with self.ws.lock:
            live = {(t.project.slug, t.ticket_id) for t in self.engine.live()}
            return chat.context(target, self.ws, live)

    def a_models(self) -> None:
        """Choose the models an agent uses: for every run, a stage, or a
        ticket's complexity (DB-049)."""
        names = sorted(self.settings.profiles)
        width = max(len(n) for n in names)
        picked = dialogs.menu(
            self.stdscr, "Models",
            [f"{n:<{width}}  {models.describe(self.settings.profiles[n])}"
             for n in names],
            start=names.index(self.settings.agent)
            if self.settings.agent in names else 0,
            text="Which agent's models? Each can use one model for every "
                 "run, one for a stage\n(design, planning, ...), and one "
                 "for each complexity of ticket it builds and tests.")
        if picked is None:
            return
        name = names[picked]
        kind = models.kind_of(self.settings.profiles[name])
        start = 0
        while True:
            profile = self.settings.profiles[name]
            rows: List[str] = []
            keys: List[str] = []
            if kind == models.KIND_CLAUDE:
                rows.append("Preset: Fable to design and plan, Opus for "
                            "complex tickets, Sonnet for the rest")
                keys.append("preset")
            for key, label in models.ROLES:
                rows.append(f"{label:<40} {profile.models.get(key) or '-'}")
                keys.append(key)
            rows.append("Clear every model (the agent's own default)")
            keys.append("clear")
            choice = dialogs.menu(
                self.stdscr, f"Models {theme.glyph('dot')} {name}", rows,
                start=start,
                text="For building, testing and code review, a ticket's "
                     "complexity comes first,\nthen the stage, then every "
                     "run. - means the line below it decides.")
            if choice is None:
                return
            start = choice
            key = keys[choice]
            if key == "preset":
                values = dict(models.CLAUDE_PRESET)
            elif key == "clear":
                if not dialogs.confirm(
                        self.stdscr, "Models",
                        f"Clear every model {name} has? It goes back to the "
                        f"agent's own default."):
                    continue
                values = dict.fromkeys(profile.models, "")
            else:
                value = self._pick_model(name, kind, key,
                                         profile.models.get(key, ""))
                if value is None:
                    continue
                values = {key: value}
            if not self._save_models(name, values):
                return

    def _save_models(self, name: str, values: Dict[str, str]) -> bool:
        """Keep agent ``name``'s models in the settings, and read them
        again; False, having said so, when they cannot be written."""
        for role, value in values.items():
            if not config.save_value(f"agent:{name}",
                                     f"model_{role}" if role else "model",
                                     value):
                dialogs.message(self.stdscr, "Models",
                                f"Could not write "
                                f"{config.config_path()}.", error=True)
                return False
        self.reload_settings()
        self.say(f"{name}: {models.describe(self.settings.profiles[name])}"
                 f". The next runs use it.")
        return True

    def a_scorecard(self) -> None:
        """How each model has done: every project from the projects screen,
        else the project showing (DB-059)."""
        if isinstance(self.view, ScorecardView):
            return
        self.views.append(ScorecardView(
            self.project(), isinstance(self.view, ProjectsView)))

    def a_shipslog(self) -> None:
        """Rules from what sent the project's tickets back (DB-058): decide
        on those that wait, else have an agent look for more."""
        project = self.project()
        assert project is not None
        rules = shipslog.load(project)
        if shipslog.in_state(rules, shipslog.PROPOSED):
            self._decide_rules(project)
            return
        if self.engine.reading_failures(project):
            self.say("An agent is reading what sent tickets back; its rules "
                     "will wait here.")
            return
        with self.ws.lock:
            failures = shipslog.gather(project.tickets.values())
        accepted, rejected = (len(shipslog.in_state(rules, state)) for state
                              in (shipslog.ACCEPTED, shipslog.REJECTED))
        agent = self.settings.profile(project.agent).name
        tickets = len({f.ticket for f in failures})
        text = (f"{project.name}'s code tickets were sent back "
                f"{plural(len(failures), 'time')}, {plural(tickets, 'ticket')}"
                f" in all.")
        if accepted or rejected:
            text += (f" You have accepted {plural(accepted, 'rule')} so far "
                     f"and rejected {rejected}.")
        if not shipslog.enough(failures):
            dialogs.message(
                self.stdscr, "Ship's log", "\n".join(wrap(
                    f"{text} A rule needs the same mistake in "
                    f"{shipslog.FEWEST_TICKETS} tickets or more, so there is "
                    f"nothing to read yet.", 60)))
            return
        if not dialogs.confirm(
                self.stdscr, "Ship's log",
                f"{text}\n\nHave {agent} read why, and propose rules that "
                f"would have prevented what recurs? It is one run, and "
                f"changes nothing: you accept or reject each rule."):
            return
        why = self.engine.read_failures(project)
        self.say(f"Ship's log: {why}." if why else
                 f"{agent} is reading what sent tickets back; View > Ship's "
                 f"log shows the rules when the log says they are there.")

    def _decide_rules(self, project: Project) -> None:
        """The rules proposed, one at a time."""
        waiting = shipslog.in_state(shipslog.load(project),
                                    shipslog.PROPOSED)
        done = {shipslog.ACCEPTED: 0, shipslog.REJECTED: 0}
        for number, rule in enumerate(waiting, 1):
            title = (f"Ship's log {theme.glyph('dot')} rule {number} of "
                     f"{len(waiting)}")
            draft = rule["rule"]
            state = ""
            while not state:
                choice = dialogs.menu(
                    self.stdscr, title,
                    ["Accept: add it to Lessons in AGENTS.md",
                     "Edit it, then accept",
                     "Reject: do not propose it again",
                     "Leave it for later"],
                    text="\n".join(wrap(rule_text(rule), 64)))
                if choice is None:
                    break
                if choice == 3:
                    state = shipslog.PROPOSED
                    continue
                wording = rule["rule"]
                if choice == 1:
                    typed = dialogs.prompt(
                        self.stdscr, title, "The rule, on one line:",
                        draft)
                    if typed is None or not typed.strip():
                        continue
                    wording = draft = typed
                wanted = shipslog.REJECTED if choice == 2 \
                    else shipslog.ACCEPTED
                with self.ws.lock:
                    problem = shipslog.decide(project, rule["id"], wanted,
                                              time.time(), wording)
                    if not problem:
                        project.log(model.STAGE_SHIPSLOG, LOG_EVENT,
                                    f"Rule {rule['id']} {wanted}: "
                                    f"{shipslog.one_line(wording)}")
                if problem:
                    dialogs.message(self.stdscr, "Ship's log",
                                    "\n".join(wrap(f"Not accepted: "
                                                   f"{problem}.", 60)),
                                    error=True)
                    continue
                state = wanted
                done[state] += 1
            if not state:
                break
        left = len(shipslog.in_state(shipslog.load(project),
                                     shipslog.PROPOSED))
        self.say(f"Ship's log: {done[shipslog.ACCEPTED]} accepted, "
                 f"{done[shipslog.REJECTED]} rejected"
                 + (f", {left} waiting" if left else "")
                 + (". Tickets started from now on read them."
                    if done[shipslog.ACCEPTED] else "."))

    def a_scorecard_use(self) -> None:
        """Set a model the scorecard suggests, once the person agrees."""
        view = self.view
        if not isinstance(view, ScorecardView):
            return
        view.count(self, fresh=True)
        offers = view.offers
        if not offers:
            self.say("The scorecard has no model to suggest.")
            return
        picked: Optional[int] = 0
        if len(offers) > 1:
            picked = dialogs.menu(
                self.stdscr, "Suggestions",
                [f"{o.agent}: {o.model} for {o.role} ({o.passed} of "
                 f"{o.judged}, now {o.current_passed} of {o.current_judged})"
                 for o in offers])
        if picked is None:
            return
        offer = offers[picked]
        reach = "its designs" if offer.role == offer.stage else \
            f"building, testing and code review of {offer.role} tickets"
        if dialogs.confirm(
                self.stdscr, "Use this model?",
                f"{suggestion_text(offer)}\n\nThis sets {offer.agent}'s "
                f"model for {reach}, in every project. The tickets were not "
                f"shared out at random, so this is a hint, not proof."):
            self._save_models(offer.agent, {offer.role: offer.model})
            view.count(self, fresh=True)

    def a_trials(self) -> None:
        """Two agents build one ticket, and the best is kept (DB-060): start
        them, or see how they do and choose."""
        project, ticket = self.project(), self.ticket()
        assert project is not None and ticket is not None
        if trials.sides(project, ticket):
            self._show_trials(project, ticket)
            return
        title = f"Sea trials {theme.glyph('dot')} {ticket.id}"
        why = self.engine.trial_problem(project, ticket)
        if why:
            dialogs.message(self.stdscr, title, "\n".join(wrap(
                f"Not for this ticket: {why}.", 60)))
            return
        picks: List[Tuple[str, str]] = []
        while len(picks) < 2:
            pick = self._pick_entrant(title, len(picks) + 1, ticket)
            if pick is None:
                return
            if pick in picks:
                dialogs.message(self.stdscr, title, "That is the first "
                                "entrant again. Choose another agent or "
                                "another model.")
                continue
            picks.append(pick)
        names = " and ".join(f"{a} on {m}" if m else a for a, m in picks)
        cap = self.settings.ticket_tokens
        if not dialogs.confirm(
                self.stdscr, title,
                f"Have {names} each build {ticket.id}, on branches of their "
                f"own, neither knowing of the other?\n\nIt costs about "
                f"twice as much as one: both are built, tested and reviewed "
                f"in full, with one round of fixing each, and if both pass "
                f"an agent judges between them."
                + (f" The ticket's cap of {tokens(cap)} tokens counts both."
                   if cap else "")
                + (" Auto-approve is on: the winner is merged without "
                   "waiting for you." if project.auto_approve else "")):
            return
        why = self.engine.start_trial(project, ticket, picks)
        self.say(f"No sea trials: {why}." if why else
                 f"{ticket.id}: sea trials started, {names}"
                 + ("." if project.state == model.RUNNING else
                    "; they begin once the project runs (s starts it)."))

    def _pick_entrant(self, title: str, number: int, ticket: Ticket
                      ) -> Optional[Tuple[str, str]]:
        """An agent and a model for one entrant."""
        names = sorted(self.settings.profiles,
                       key=lambda n: (n != self.settings.agent, n))
        choice = dialogs.menu(
            self.stdscr, title, names,
            text=f"Entrant {number} of 2: which agent?")
        if choice is None:
            return None
        profile = self.settings.profile(names[choice])
        usual = models.choose(profile, model.STAGE_IMPLEMENT,
                              model.complexity_of(ticket))
        chosen = self._pick_model(
            profile.name, models.kind_of(profile), "", usual,
            none=f"(what it builds this ticket with now: "
                 f"{usual or 'its own default'})")
        return None if chosen is None else (profile.name, chosen or usual)

    def _show_trials(self, project: Project, ticket: Ticket) -> None:
        with self.ws.lock:
            entrants = [e for e in trials.sides(project, ticket)
                        if not trials.gone(e)]
            choosable = trials.choosable(project, ticket)
            text = trials.summary(project, ticket) + "\n\n" + "\n".join(
                trials.result_line(e)
                for e in trials.sides(project, ticket))
        rows: List[Tuple[str, str, Optional[Ticket]]] = [
            (f"See what {trials.side(e)} changed", "diff", e)
            for e in entrants]
        rows += [(f"Carry on with {trials.side(e)}'s work"
                  + ("" if trials.passed(e) else ", to be fixed"),
                  "choose", e) for e in choosable]
        if trials.unsettled(ticket) \
                and ticket.column != model.CANCELLED:
            rows.append(("Call the sea trials off, and build it as usual",
                         "end", None))
        rows.append(("Close", "", None))
        choice = dialogs.menu(
            self.stdscr, f"Sea trials {theme.glyph('dot')} {ticket.id}",
            [label for label, _, _ in rows],
            text="\n".join(line for part in text.split("\n")
                           for line in (wrap(part, 64) or [""])))
        if choice is None:
            return
        _, what, entrant = rows[choice]
        if what == "diff" and entrant is not None:
            with self.ws.lock:
                path = trials.write_diff(project, ticket, entrant)
            if path is None:
                self.say(f"{trials.side(entrant)} has committed no changes "
                         f"yet: they are in "
                         f"{project.worktree_dir(entrant.id)}.")
                return
            self.views.append(FileView(project, path))
        elif what == "choose" and entrant is not None:
            if ticket.trial.get("winner") and not dialogs.confirm(
                    self.stdscr, "Take the other's work",
                    f"Make {trials.side(entrant)}'s work ({trials.who(entrant)})"
                    f" {ticket.id}'s, in place of what it has now?\n\nThe "
                    f"present work is kept until the ticket is Done or "
                    f"cancelled, so you can change your mind."):
                return
            why = self.engine.choose_entrant(project, ticket, entrant)
            self.say(f"Not chosen: {why}." if why else
                     f"{ticket.id} carries on with {trials.side(entrant)}'s "
                     f"work, in {model.column_title(ticket.column)}.")
        elif what == "end" and dialogs.confirm(
                self.stdscr, "Call the sea trials off",
                f"Stop both entrants and remove their work?\n\n{ticket.id} "
                f"goes back to Backlog and is built as usual."):
            self.engine.end_trial(project, ticket)
            self.say(f"{ticket.id}: sea trials called off.")

    def _in_trials(self, ticket: Ticket, what: str) -> bool:
        """Refuse what cannot be done while sea trials have no winner."""
        if not trials.unsettled(ticket):
            return False
        self.say(f"{ticket.id} {what} while its sea trials have no winner: "
                 f"Ticket > Sea trials.")
        return True

    def _pick_model(self, name: str, kind: str, role: str,
                    current: str, none: str = "") -> Optional[str]:
        """A model for ``role`` of agent ``name``: "" for none of its own,
        None when the person goes back."""
        self.say("Models: getting the models it offers...")
        offered = models.offered(kind)
        label = models.role_label(role) or role
        width = max([len(n) for n, _ in offered] or [0])
        rows = [none or ("(none: the line above decides)" if role else
                         "(none: the agent's own default)")]
        rows += [f"{n:<{width}}  {note}".rstrip() for n, note in offered]
        rows.append("Another model (type its name)...")
        names = [n for n, _ in offered]
        start = names.index(current) + 1 if current in names else 0
        choice = dialogs.menu(
            self.stdscr, f"{name} {theme.glyph('dot')} {label}", rows,
            start=start,
            text={models.KIND_CLAUDE: "Claude Code's aliases always mean the "
                                      "latest of each model; a full model "
                                      "name pins one.",
                  models.KIND_CODEX: "Type the name of a model your Codex "
                                     "account offers.",
                  models.KIND_LOCAL: "Your Ollama's models that can call "
                                     "tools; yardarm makes the long-context "
                                     "copy the agent needs.",
                  models.KIND_OLLAMA_CLOUD: "Ollama's cloud models."}.get(
                kind, "Type the name the agent's --model takes."))
        if choice is None:
            return None
        if choice == 0:
            return ""
        if choice == len(rows) - 1:
            typed = dialogs.prompt(self.stdscr, f"{name} {theme.glyph('dot')} "
                                   f"{label}", "Model name:", current)
            if typed is None or not typed.strip():
                return None
            value = typed.strip()
        else:
            value = names[choice - 1]
        try:
            return models.prepare(kind, value)
        except Exception as exc:                 # Ollama said no
            dialogs.message(self.stdscr, "Models", f"{value}: {exc}",
                            error=True)
            return None

    def a_complexity(self) -> None:
        """Say how complex a ticket is, or leave it to its designer."""
        project, ticket = self.project(), self.ticket()
        assert project is not None and ticket is not None
        rated = ticket.complexity or "not rated yet"
        options = list(model.COMPLEXITIES) + [
            f"As the designer rated it ({rated})"]
        current = ticket.complexity_owner
        choice = dialogs.menu(
            self.stdscr, f"Complexity {theme.glyph('dot')} {ticket.id}",
            options,
            start=model.COMPLEXITIES.index(current) if current else 3,
            text="It can choose the model that builds, tests and reviews "
                 "the ticket\n(≡ > Models).")
        if choice is None:
            return
        with self.ws.lock:
            ticket.complexity_owner = model.COMPLEXITIES[choice] \
                if choice < 3 else ""
            project.save_ticket(ticket)
            project.log(ticket.id, LOG_EVENT, "Complexity set to "
                        f"{model.complexity_of(ticket) or 'unrated'}")
        self.say(f"{ticket.id} is {model.complexity_of(ticket) or 'unrated'}.")

    def a_ollama_cloud(self) -> None:
        """Set up the agent 'ollama-cloud': Claude Code on Ollama's cloud."""
        if self.cloud_setup is not None and self.cloud_setup.is_alive():
            self.say("Ollama cloud: still checking the model...")
            return
        self.say("Ollama cloud: getting the list of models...")
        try:
            names = ollamacloud.models()
        except ollamacloud.CloudError as exc:
            dialogs.message(self.stdscr, "Ollama cloud", str(exc), error=True)
            return
        if not names:
            dialogs.message(self.stdscr, "Ollama cloud",
                            "Ollama listed no cloud models.", error=True)
            return
        labels = [name + ("  (Ollama's choice for Claude Code)"
                          if name == ollamacloud.DEFAULT_MODEL else "")
                  for name in names]
        picked = dialogs.menu(
            self.stdscr, "Ollama cloud", labels,
            text="Which model? It runs on Ollama's servers, and Claude Code "
                 "works with it\nas the agent 'ollama-cloud'. You need an "
                 "Ollama account and API key:\n" + ollamacloud.KEYS_PAGE)
        if picked is None:
            return
        name = names[picked]
        key = self._cloud_key()
        if not key:
            return
        default = dialogs.confirm(
            self.stdscr, "Ollama cloud",
            f"Make 'ollama-cloud' ({name}) the agent every project uses? "
            f"A project with an agent of its own keeps it. No adds the "
            f"agent only: choose it with Project > Agent.", default_yes=True)

        def work() -> None:
            try:
                outcome = ollamacloud.setup(name, key, make_default=default)
            except ollamacloud.CloudError as exc:
                self.say(f"Ollama cloud: {exc} Nothing was changed.")
                return
            except Exception as exc:              # never lose the thread
                self.say(f"Ollama cloud setup failed: {exc!r}")
                return
            self.reload_settings()
            with self.ws.lock:
                projects = list(self.ws.projects.values())
            for project in projects:
                project.log("", LOG_EVENT, f"Agent 'ollama-cloud' set up: "
                            f"Claude Code on Ollama's {outcome.model}"
                            + (", the default agent" if outcome.default
                               else ""))
            self.say(f"Ollama cloud ready: {outcome.model} answered "
                     f"{outcome.reply[:30]!r}; "
                     + ("it is now the default agent." if outcome.default
                        else "choose it with Project > Agent."))

        self.say(f"Ollama cloud: asking {name} for a reply...")
        self.cloud_setup = threading.Thread(target=work, daemon=True,
                                            name="ollama-cloud")
        self.cloud_setup.start()

    def _cloud_key(self) -> str:
        """The Ollama API key to use; "" when the person goes back."""
        return self._api_key("Ollama API key", ollamacloud.saved_key(),
                             ollamacloud.KEYS_PAGE, ollamacloud.key_path())

    def _api_key(self, title: str, saved: str, page: str, path: str) -> str:
        """The API key to use: the saved one, the clipboard's or typed;
        "" when the person goes back."""
        options = []
        if saved:
            options.append(("saved", f"Use the saved key (ending "
                                     f"{saved[-4:]})"))
        options += [("clipboard", "Paste it from the clipboard"),
                    ("type", "Type or paste it here")]
        choice = dialogs.menu(
            self.stdscr, title, [label for _, label in options],
            text="Make a key at " + page + "\nIt is kept in " + path
                 + ", which only you can read.")
        if choice is None:
            return ""
        how = options[choice][0]
        if how == "saved":
            return saved
        if how == "clipboard":
            key = ollamacloud.clean_key(ollamacloud.clipboard())
            if not key:
                dialogs.message(self.stdscr, title,
                                "The clipboard is empty: copy the key "
                                "first.", error=True)
            return key
        typed = dialogs.prompt(self.stdscr, title, "API key:", secret=True)
        return ollamacloud.clean_key(typed or "")

    def a_gemini(self) -> None:
        """Set up the agent 'gemini': Google's Gemini CLI on a Gemini
        model, with the person's Gemini API key."""
        if self.cloud_setup is not None and self.cloud_setup.is_alive():
            self.say("Still checking the model...")
            return
        key = self._api_key("Gemini API key", gemini.saved_key(),
                            gemini.KEYS_PAGE, gemini.key_path())
        if not key:
            return
        self.say("Google Gemini: getting the list of models...")
        try:
            names = gemini.models(key)
        except gemini.GeminiError as exc:
            dialogs.message(self.stdscr, "Google Gemini", str(exc),
                            error=True)
            return
        if not names:
            dialogs.message(self.stdscr, "Google Gemini",
                            "Google listed no Gemini models for this key.",
                            error=True)
            return
        labels = [name + ("  (suggested)" if i == 0 else "")
                  for i, name in enumerate(names)]
        picked = dialogs.menu(
            self.stdscr, "Google Gemini", labels,
            text="Which model? Google's Gemini CLI works with it as the "
                 "agent 'gemini',\npaid for by your Gemini API key.")
        if picked is None:
            return
        name = names[picked]
        default = dialogs.confirm(
            self.stdscr, "Google Gemini",
            f"Make 'gemini' ({name}) the agent every project uses? "
            f"A project with an agent of its own keeps it. No adds the "
            f"agent only: choose it with Project > Agent.", default_yes=True)

        def work() -> None:
            try:
                outcome = gemini.setup(name, key, make_default=default)
            except gemini.GeminiError as exc:
                self.say(f"Google Gemini: {exc} Nothing was changed.")
                return
            except Exception as exc:              # never lose the thread
                self.say(f"Google Gemini setup failed: {exc!r}")
                return
            self.reload_settings()
            with self.ws.lock:
                projects = list(self.ws.projects.values())
            for project in projects:
                project.log("", LOG_EVENT, f"Agent 'gemini' set up: the "
                            f"Gemini CLI on {outcome.model}"
                            + (", the default agent" if outcome.default
                               else ""))
            self.say(f"Google Gemini ready: {outcome.model} answered "
                     f"{outcome.reply[:30]!r}; "
                     + ("it is now the default agent." if outcome.default
                        else "choose it with Project > Agent."))

        self.say(f"Google Gemini: asking {name} for a reply...")
        self.cloud_setup = threading.Thread(target=work, daemon=True,
                                            name="gemini")
        self.cloud_setup.start()

    def a_agy(self) -> None:
        """Set up the agent 'agy': Google's Antigravity CLI, signed in with
        the person's own Google account."""
        if self.cloud_setup is not None and self.cloud_setup.is_alive():
            self.say("Still checking the model...")
            return
        self.say("Antigravity: checking agy is signed in...")
        try:
            agy.check_signed_in()
            names = agy.models()
        except agy.AgyError as exc:
            dialogs.message(self.stdscr, "Antigravity", str(exc), error=True)
            return
        labels = ["agy's own choice of model"] + names
        picked = dialogs.menu(
            self.stdscr, "Antigravity", labels,
            text="Which model? Google's Antigravity CLI (agy) works with it "
                 "as the agent 'agy',\nsigned in with your own Google "
                 "account (agy login).")
        if picked is None:
            return
        name = "" if picked == 0 else names[picked - 1]
        shown = name or "agy's choice"
        default = dialogs.confirm(
            self.stdscr, "Antigravity",
            f"Make 'agy' ({shown}) the agent every project uses? A project "
            f"with an agent of its own keeps it. No adds the agent only: "
            f"choose it with Project > Agent.", default_yes=True)

        def work() -> None:
            try:
                outcome = agy.setup(name, make_default=default)
            except agy.AgyError as exc:
                self.say(f"Antigravity: {exc} Nothing was changed.")
                return
            except Exception as exc:              # never lose the thread
                self.say(f"Antigravity setup failed: {exc!r}")
                return
            self.reload_settings()
            with self.ws.lock:
                projects = list(self.ws.projects.values())
            for project in projects:
                project.log("", LOG_EVENT, f"Agent 'agy' set up: the "
                            f"Antigravity CLI on {shown}"
                            + (", the default agent" if outcome.default
                               else ""))
            self.say(f"Antigravity ready: agy answered "
                     f"{outcome.reply[:30]!r}; "
                     + ("it is now the default agent." if outcome.default
                        else "choose it with Project > Agent."))

        self.say(f"Antigravity: asking agy ({shown}) for a reply...")
        self.cloud_setup = threading.Thread(target=work, daemon=True,
                                            name="agy")
        self.cloud_setup.start()

    def a_local_model(self) -> None:
        """Set up the agent 'local': Claude Code on a model the local Ollama
        runs."""
        if self.cloud_setup is not None and self.cloud_setup.is_alive():
            self.say("Still checking the model...")
            return
        self.say("Local model: asking Ollama for its models...")
        try:
            localmodel.check_running()
            found = localmodel.models()
        except localmodel.LocalError as exc:
            dialogs.message(self.stdscr, "Local model", str(exc), error=True)
            return
        if not found:
            dialogs.message(self.stdscr, "Local model",
                            "Ollama has no models yet. Pull one with, for "
                            "example, `ollama pull qwen3:8b`, and try again.",
                            error=True)
            return
        total = localmodel.memory()
        best = localmodel.recommended(found, total)

        def label(m: localmodel.Model) -> str:
            notes = [localmodel.gib(m.size)] if m.size else []
            if not m.tools:
                notes.append("no tool calling")
            elif m is best:
                notes.append("recommended")
            elif not m.fits(total):
                notes.append("too big for this machine")
            return f"{m.name}  ({', '.join(notes)})" if notes else m.name

        start = found.index(best) if best is not None else 0
        picked = dialogs.menu(
            self.stdscr, "Local model", [label(m) for m in found],
            start=start,
            text="Which model? Claude Code works with it as the agent "
                 "'local', on this machine\n"
                 + (f"({localmodel.gib(total)} of memory). " if total else "")
                 + "Ollama must be running whenever it works.")
        if picked is None:
            return
        chosen = found[picked]
        if not chosen.tools:
            dialogs.message(self.stdscr, "Local model",
                            f"{chosen.name} cannot call tools, which Claude "
                            f"Code needs: choose another model.", error=True)
            return
        default = dialogs.confirm(
            self.stdscr, "Local model",
            localmodel.advice(chosen, total) + "\n\n"
            f"Make 'local' ({chosen.name}) the agent every project uses? A "
            f"project with an agent of its own keeps it. No adds the agent "
            f"only: choose it with Project > Agent.", default_yes=True)
        name = chosen.name

        def work() -> None:
            try:
                outcome = localmodel.setup(name, make_default=default)
            except localmodel.LocalError as exc:
                self.say(f"Local model: {exc} Nothing was changed.")
                return
            except Exception as exc:              # never lose the thread
                self.say(f"Local model setup failed: {exc!r}")
                return
            self.reload_settings()
            with self.ws.lock:
                projects = list(self.ws.projects.values())
            for project in projects:
                project.log("", LOG_EVENT, f"Agent 'local' set up: Claude "
                            f"Code on Ollama's {outcome.copy}"
                            + (", the default agent" if outcome.default
                               else ""))
            self.say(f"Local model ready: {outcome.copy} answered "
                     f"{outcome.reply[:30]!r}; "
                     + ("it is now the default agent." if outcome.default
                        else "choose it with Project > Agent."))

        self.say(f"Local model: loading {name} and asking it for a reply "
                 f"(the first load can take minutes)...")
        self.cloud_setup = threading.Thread(target=work, daemon=True,
                                            name="local-model")
        self.cloud_setup.start()

    def a_quit(self) -> None:
        """F10, Ctrl-C and Exit: always asked first, No the default, so a
        stray key does not end the session."""
        live = self.engine.live_runs()
        text = "Quit yardarm?"
        if live:
            text = (f"{plural(live, 'agent run')} going. Quitting stops "
                    f"{'it' if live == 1 else 'them'};\nthe work is "
                    f"picked up again the next time yardarm runs.\n\n"
                    + text)
        if dialogs.confirm(self.stdscr, "Quit", text):
            self.running = False

    # -- projects ---------------------------------------------------------------
    def a_new_project(self) -> None:
        name = dialogs.prompt(self.stdscr, "New project", "Project name:",
                              notes=[f"It gets a directory of its own in "
                                     f"{self.ws.root}"])
        if not name or not name.strip():
            return
        name = name.strip()
        key = dialogs.prompt(self.stdscr, "New project",
                             "Ticket key -- the letters ticket numbers start "
                             "with:", default=model.project_key(name))
        if key is None:
            return
        key = re.sub(r"[^A-Za-z0-9]", "", key).upper()[:6] \
            or model.project_key(name)
        agent = self._choose_agent(None)
        if agent is None:
            return
        with self.ws.lock:
            project = self.ws.create_project(name, key, git=self.settings.git)
            if agent != self.settings.agent:
                project.agent = agent
                project.save()
        self.views[0].select(self, project)  # type: ignore[attr-defined]
        del self.views[1:]
        self.views.append(BoardView(project))
        text = self.edit_file(f"Requirements {theme.glyph('dot')} {name}",
                              project.requirements_file, REQUIREMENTS_HINT)
        if text is not None:
            with self.ws.lock:
                project.set_requirements(text)
                project.log("", LOG_EVENT, "Requirements written")
        self.say(f"{name} created. n adds a ticket, P plans tickets from the "
                 f"requirements, s starts processing.")

    def _choose_agent(self, project: Optional[Project],
                      by_stage: bool = False) -> Optional[str]:
        names = sorted(self.settings.profiles,
                       key=lambda n: (n != self.settings.agent, n))
        current = (project.agent or self.settings.agent) if project \
            else self.settings.agent
        labels = [name + ("  (the default)" if name == self.settings.agent
                          else "") for name in names]
        if by_stage:
            labels.append("By stage...")
        choice = dialogs.menu(self.stdscr, "Agent", labels,
                              text="Which agent works on this project?",
                              start=names.index(current)
                              if current in names else 0)
        if choice is None:
            return None
        return BY_STAGE if choice == len(names) else names[choice]

    def a_requirements(self) -> None:
        project = self.project()
        assert project is not None
        text = self.edit_file(f"Requirements {theme.glyph('dot')} {project.name}",
                              project.requirements_file, REQUIREMENTS_HINT)
        if text is None:
            return
        with self.ws.lock:
            if not self._external_editor():
                project.set_requirements(text)
            project.log("", LOG_EVENT, "Requirements updated")
        self.say("Requirements saved. Runs from now on read the new text.")

    def a_conventions(self) -> None:
        """Edit the project's conventions, workspace/AGENTS.md; a project
        made before 0.10 is offered one first."""
        project = self.project()
        assert project is not None
        path = project.conventions_file
        if not os.path.exists(path):
            if not dialogs.confirm(
                    self.stdscr, f"Conventions {theme.glyph('dot')} "
                    f"{project.name}",
                    f"{project.name} has no AGENTS.md yet: the file every "
                    f"agent reads to learn how the project is built, run "
                    f"and tested. Make one from the template (and a "
                    f"CLAUDE.md that brings it in for Claude Code)?",
                    default_yes=True):
                return
            with self.ws.lock:
                project.add_conventions()
                project.log("", LOG_EVENT, "Conventions file made: "
                            "workspace/AGENTS.md")
        text = self.edit_file(f"Conventions {theme.glyph('dot')} "
                              f"{project.name}", path, CONVENTIONS_HINT)
        if text is None:
            return
        with self.ws.lock:
            if not self._external_editor():
                project.set_conventions(text)
            project.log("", LOG_EVENT, "Conventions updated (AGENTS.md)")
        self.say("AGENTS.md saved. Runs from now on read it.")

    def a_start(self) -> None:
        project = self.project()
        assert project is not None
        if project.state == model.RUNNING:
            self.say(f"{project.name} is already running.")
            return
        self.engine.start_project(project)
        self.say(f"{project.name}: processing started.")

    def a_pause(self) -> None:
        project = self.project()
        assert project is not None
        if project.state == model.PAUSED and not self.engine.tasks_for(
                project):
            self.say(f"{project.name} is already paused.")
            return
        going = [t for t in self.engine.tasks_for(project) if not t.discard]
        stop = False
        if going:
            choice = dialogs.menu(
                self.stdscr, f"Pause {project.name}",
                ["Stop the running work now (it is redone when you start "
                 "again)",
                 "Let the running work finish; start nothing new"],
                text=f"{plural(len(going), 'agent run')} going: "
                     + ", ".join(t.describe() for t in going[:4]))
            if choice is None:
                return
            stop = choice == 0
        stopped = self.engine.pause_project(project, stop)
        self.say(f"{project.name}: paused"
                 + (f", {plural(stopped, 'run')} stopped" if stopped else ""))

    def a_restart(self) -> None:
        project = self.project()
        assert project is not None
        if not dialogs.confirm(
                self.stdscr, "Restart from current state",
                f"Restart {project.name}?\n\n"
                "Anything running on it is stopped, the project is re-read\n"
                "from disk, retry counts are cleared, and processing starts\n"
                "again from the board as it stands."):
            return
        self.engine.restart_project(project)
        if isinstance(self.view, BoardView):
            self.view.project = project
        self.say(f"{project.name}: restarted from the current state.")

    def a_stop_all(self) -> None:
        live = self.engine.live_runs()
        total = self.engine.process_total()
        if not dialogs.confirm(
                self.stdscr, "Stop all agents",
                f"Stop every agent run now ({live} going, {total} processes)\n"
                "and pause every project?\n\n"
                "The work is picked up again when you start a project (s)."):
            return
        runs, stopped = self.engine.stop_all("you stopped every agent")
        self.say(f"Stopped {plural(runs, 'run')} and "
                 f"{plural(stopped, 'process', 'processes')}; every project "
                 f"is paused (s starts one again).")

    def a_plan(self) -> None:
        project = self.project()
        assert project is not None
        if self.engine.planning(project):
            self.say("Planning is already going for this project.")
            return
        if project.questions():
            self.answer_questions(project)
            return
        if not project.requirements_written() and not dialogs.confirm(
                self.stdscr, "Plan tickets",
                "The requirements are still the empty template.\n"
                "Plan tickets anyway?"):
            return
        self.engine.plan(project)
        agent = self.settings.profile(project.agent).name
        if self.settings.questions:
            self.say(f"{agent} is reading {project.name}'s requirements for "
                     f"anything to ask you before planning.")
        else:
            self.say(f"Planning tickets for {project.name} with {agent}; "
                     f"they arrive in the Backlog.")

    def offer_questions(self) -> None:
        """Questions about the requirements that arrive for the project on
        screen open by themselves, once; those from before yardarm opened
        wait for P."""
        project = self.project()
        if project is None or not os.path.exists(project.questions_file):
            return
        asked = project.questions_asked()
        if self.offered.get(project.slug) == asked:
            return
        self.offered[project.slug] = asked
        if asked >= self.opened:
            self.answer_questions(project)

    def answer_questions(self, project: Project) -> None:
        """The questions asked before planning, one at a time; the answers
        go into the requirements and planning starts."""
        questions = project.questions()
        if not questions:
            return
        self.offered[project.slug] = project.questions_asked()
        agent = self.settings.profile(project.agent).name
        count = len(questions)
        intro = (f"Before planning, {agent} has "
                 f"{plural(count, 'question')} about what the requirements "
                 f"leave open, where the answer changes what gets built. "
                 f"Your answers are added to requirements.md, under "
                 f"Decisions, and planning reads them.")
        choice = dialogs.menu(
            self.stdscr, f"Questions {theme.glyph('dot')} {project.name}",
            ["Answer them, one at a time", "Plan without answering",
             "Later (P on the project asks again)"],
            text="\n".join(wrap(intro, 60)))
        if choice not in (0, 1):
            self.say("The questions wait: P on the project answers them.")
            return
        answers: List[Tuple[str, str]] = []
        for number, item in enumerate(questions if choice == 0 else [], 1):
            notes = wrap(item["question"], 64)
            if item["why"]:
                notes += [""] + wrap(f"Why it matters: {item['why']}", 64)
            notes += ["", "Blank skips it. Esc plans with the answers so "
                          "far."]
            answer = dialogs.prompt(
                self.stdscr, f"Question {number} of {count}",
                "Your answer to the question below:", notes=notes)
            if answer is None:
                break
            answers.append((item["question"], answer))
        if not self.engine.answer(project, answers):
            self.say("Planning is already going for this project.")
            return
        given = sum(1 for _, answer in answers if answer.strip())
        plan = f"planning tickets for {project.name} with {agent}."
        self.say(f"{plural(given, 'answer')} added to the requirements; "
                 f"{plan}" if given else plan[0].upper() + plan[1:])

    # -- the manual ------------------------------------------------------------
    def _pick_motif(self, project: Project, title: str
                    ) -> Optional[manual.Motif]:
        """A motif from the built-in looks and the suggested ones; None when
        the person chose to have some suggested, or nothing."""
        current = manual.load_motif(project.manual_dir)
        choices = list(self.engine.suggested_motifs(project)) \
            + list(manual.MOTIFS)
        labels = []
        for motif in choices:
            first = motif.description.split(". ")[0].rstrip(".")
            tag = " (suggested)" if motif.source == "suggested" else \
                " (yours)" if motif.source == "yours" else ""
            here = " *" if current and current.name == motif.name else ""
            labels.append(truncate(f"{motif.ornament} {motif.name}{tag}{here}"
                                   f" -- {first}", 72))
        labels.append("Suggest new ones for this project...")
        labels.append("Describe the look you want...")
        choice = dialogs.menu(
            self.stdscr, title, labels,
            text="The motif is the book's look: its colours, type and "
                 "ornament.\nSuggested ones are an agent's ideas for "
                 "this project.")
        if choice is None:
            return None
        if choice < len(choices):
            return choices[choice]
        wishes = ""
        if choice == len(choices) + 1:
            wishes = dialogs.prompt(
                self.stdscr, "Your motif", "What should the book look and "
                "feel like?", notes=["An agent turns it into three motifs "
                                     "to choose from."]) or ""
            if not wishes.strip():
                return None
        self._suggest(project, wishes)
        return None

    def _suggest(self, project: Project, wishes: str) -> None:
        if not self.engine.suggest_motifs(project, wishes):
            self.say("Motifs are already being suggested for this project.")
            return
        self.say("Suggesting motifs; when they arrive (see the log), "
                 "Manual > Choose motif lists them.")

    def a_manual_start(self) -> None:
        project = self.project()
        assert project is not None
        if self.engine.has_manual(project):
            self.say(f"{project.name} has a manual already: Manual > Update "
                     f"asks for a full pass over it.")
            return
        motif = self._pick_motif(project, "Start a manual: choose its motif")
        if motif is not None:
            self._start_manual(project, motif)

    def _start_manual(self, project: Project, motif: manual.Motif) -> None:
        """Start the project's manual in ``motif``, once an author is
        given."""
        author = dialogs.prompt(
            self.stdscr, "Start a manual", "Author, for the title and "
            "copyright pages:",
            default=manual.git_author(project.workspace_dir))
        if author is None or not author.strip():
            return
        ticket = self.engine.start_manual(project, author.strip(), motif)
        self.say(f"Manual started in the {motif.name} motif; {ticket.id} "
                 f"writes the first edition when the project runs.")

    def a_manual_motif(self) -> None:
        project = self.project()
        assert project is not None
        motif = self._pick_motif(project, "Choose the manual's motif")
        if motif is None:
            return
        if not self.engine.has_manual(project):
            # Motifs can be suggested before there is a manual to wear one
            # (DB-051): offer to start it, rather than seem to do nothing.
            if dialogs.confirm(
                    self.stdscr, "Start a manual",
                    f"{project.name} has no manual yet. Start one in the "
                    f"{motif.name} motif? A ticket is added to write it, and "
                    f"agents work on it when the project runs.", default_yes=True):
                self._start_manual(project, motif)
            return
        self.engine.set_motif(project, motif)
        self.say(f"The manual is now in the {motif.name} motif; Manual > "
                 f"Build shows it.")

    def a_manual_suggest(self) -> None:
        project = self.project()
        assert project is not None
        wishes = dialogs.prompt(
            self.stdscr, "Suggest motifs", "What should the book feel like? "
            "(blank: let the agent choose)")
        if wishes is None:
            return
        self._suggest(project, wishes)

    def a_manual_build(self) -> None:
        project = self.project()
        assert project is not None
        if not self.engine.has_manual(project):
            self.say("No manual yet: Manual > Start a manual.")
            return
        out = os.path.join(project.builds_dir, f"{project.slug}-manual.html")
        path, problems = manual.build_html(project.manual_dir, out)
        text = (f"The book is built:\n{path}\n\nPrint it from the browser "
                f"for a PDF.")
        if problems:
            text += (f"\n\nThe check finds "
                     f"{plural(len(problems), 'problem')}; "
                     f"Manual > Check lists them.")
        if dialogs.confirm(self.stdscr, "Build the book",
                           text + "\n\nOpen it now?", default_yes=True):
            self.open_path(path)

    def a_manual_check(self) -> None:
        project = self.project()
        assert project is not None
        if not self.engine.has_manual(project):
            self.say("No manual yet: Manual > Start a manual.")
            return
        self.say("Checking the manual, and trying its commands on the "
                 "program...")
        self.draw()
        found = launch.resolve(project)
        problems = manual.check(project.manual_dir) + \
            runcheck.check_commands(project.manual_dir,
                                    project.workspace_dir,
                                    found.command if found else "")
        self.say("")
        if not problems:
            dialogs.message(self.stdscr, "Check the manual",
                            "The manual passes its check, and what it shows "
                            "of the program holds.")
            return
        shown = "\n".join(f"- {p}" for p in problems[:30])
        more = f"\n...and {len(problems) - 30} more" \
            if len(problems) > 30 else ""
        dialogs.message(self.stdscr, "Check the manual",
                        f"{plural(len(problems), 'problem')}:\n{shown}{more}",
                        error=True)

    def a_manual_refresh(self) -> None:
        project = self.project()
        assert project is not None
        if not self.engine.has_manual(project):
            self.say("No manual yet: Manual > Start a manual.")
            return
        ticket = self.engine.refresh_manual(project)
        self.say(f"{ticket.id} goes over the whole manual against the code.")

    def a_agent(self) -> None:
        project = self.project()
        assert project is not None
        agent = self._choose_agent(project, by_stage=True)
        if agent is None:
            return
        if agent == BY_STAGE:
            self._stage_agents(project)
            return
        with self.ws.lock:
            project.agent = "" if agent == self.settings.agent else agent
            project.save()
            project.log("", LOG_EVENT, f"Agent set to {agent}")
        own = sorted(stage for stage in project.stage_agents
                     if stage in AGENT_STAGES)
        self.say(f"{project.name} now works with {agent}"
                 + (f", except where a stage has its own ({', '.join(own)})"
                    if own else "") + ".")

    def _stage_agents(self, project: Project) -> None:
        """Choose an agent for each of a project's stages, until Esc."""
        start = 0
        while True:
            with self.ws.lock:
                rows = []
                for stage in AGENT_STAGES:
                    name = self.engine.agent_for(project, stage)
                    own = project.stage_agents.get(stage)
                    whose = ("this project's choice" if own else
                             "the settings' use_" + stage
                             if self.settings.stage_agents.get(stage) else
                             "the project's agent")
                    rows.append(f"{stage_title(stage):<14} {name}  ({whose})")
            choice = dialogs.menu(
                self.stdscr, f"Agent by stage {theme.glyph('dot')} "
                f"{project.name}", rows,
                text="Which stage? A stage of its own can be judged by an "
                     "agent other than the one that built it.", start=start)
            if choice is None:
                return
            start = choice
            stage = AGENT_STAGES[choice]
            names = sorted(self.settings.profiles)
            current = project.stage_agents.get(stage, "")
            labels = ["(no choice of its own)"] + names
            picked = dialogs.menu(
                self.stdscr, f"Agent for {stage_title(stage).lower()}", labels,
                text=f"Which agent does {stage_title(stage).lower()} on "
                     f"{project.name}?",
                start=labels.index(current) if current in names else 0)
            if picked is None:
                continue
            with self.ws.lock:
                if picked == 0:
                    project.stage_agents.pop(stage, None)
                else:
                    project.stage_agents[stage] = names[picked - 1]
                project.save()
                name = self.engine.agent_for(project, stage)
                project.log("", LOG_EVENT,
                            f"Agent for {stage} set to {name}")
            self.say(f"{project.name}: {stage} now runs with {name}.")

    def a_parallel(self) -> None:
        project = self.project()
        assert project is not None
        answer = dialogs.prompt(
            self.stdscr, "Parallel work",
            f"How many tickets of {project.name} may be worked on at once?",
            default=str(project.parallel or self.settings.project_parallel),
            notes=[f"0 uses the default ({self.settings.project_parallel}); "
                   f"at most {self.settings.max_parallel} runs go at once "
                   f"in all.",
                   "Without git worktrees, tickets share the project's",
                   "directory, so more than one can step on each other's",
                   "changes."])
        if answer is None:
            return
        try:
            value = max(0, int(answer.strip() or "0"))
        except ValueError:
            self.say("That is not a number.")
            return
        with self.ws.lock:
            project.parallel = value
            project.save()
        answer = dialogs.prompt(
            self.stdscr, "Parallel work",
            f"How many testers may check one of {project.name}'s tickets "
            f"at once?",
            default=str(project.fan_out or self.settings.fan_out),
            notes=[f"0 uses the default ({self.settings.fan_out}); at most "
                   f"{MAX_FAN_OUT}.",
                   "Above 1, a ticket's acceptance criteria are shared out",
                   "among that many test runs going side by side, and it",
                   "passes only if all of them pass. Each tester counts",
                   f"toward the {self.settings.max_parallel} runs at once "
                   f"in all (max_parallel)."])
        if answer is not None:
            try:
                testers = max(0, int(answer.strip() or "0"))
            except ValueError:
                testers = -1
            if testers >= 0:
                with self.ws.lock:
                    project.fan_out = min(MAX_FAN_OUT, testers)
                    project.save()
        self.engine.wake()
        fan = self.engine.fan_out_for(project)
        self.say(f"{project.name}: up to "
                 f"{plural(self.engine.limit_for(project), 'ticket')} at "
                 f"once, {plural(fan, 'tester')} a ticket"
                 + ("" if answer is None or testers >= 0 else
                    " (the testers were not a number, so they stay)") + ".")

    def a_auto_approve(self) -> None:
        """Turn the project's auto-approve on (asked first) or off."""
        project = self.project()
        assert project is not None
        if project.auto_approve:
            self.engine.set_auto_approve(project, False)
            self.say(f"{project.name}: auto-approve off; tickets that pass "
                     f"testing wait in Review for you.")
            return
        if not dialogs.confirm(
                self.stdscr, "Auto-approve",
                f"Let {project.name} approve its own tickets?\n\n"
                f"A ticket the AI tester passes is merged into the workspace\n"
                f"and put in Done without waiting for you in Review: the\n"
                f"tester's PASS is the approval. Tickets in Review now are\n"
                f"merged too, while the project runs. A ticket that will not\n"
                f"merge goes back to be fixed, and to Blocked after "
                f"{plural(self.settings.max_attempts, 'try', 'tries')}.\n\n"
                f"Turn auto-approve on?"):
            return
        self.engine.set_auto_approve(project, True)
        waiting = "" if project.state == model.RUNNING else \
            " (s starts the project)"
        self.say(f"{project.name}: auto-approve on; tickets that pass testing "
                 f"go to Done{waiting}.")

    # -- running it and the shell ---------------------------------------------------
    def _workspace(self, project: Project) -> str:
        os.makedirs(project.workspace_dir, exist_ok=True)
        return project.workspace_dir

    def _child_env(self, project: Project,
                   directory: str = "") -> Dict[str, str]:
        """The environment of a program or shell started for ``project``;
        ``YARDARM_WORKSPACE`` is the code it works on: ``directory`` (a
        ticket's worktree, say) or the project's workspace."""
        env = dict(os.environ)
        workspace = directory or project.workspace_dir
        env["YARDARM_PROJECT"] = project.path
        env["YARDARM_WORKSPACE"] = workspace
        # The old names too, for scripts written when yardarm was dropbuild.
        env["DROPBUILD_PROJECT"] = project.path
        env["DROPBUILD_WORKSPACE"] = workspace
        return env

    def a_shell(self) -> None:
        project = self.project()
        assert project is not None
        with self.ws.lock:
            directory, what, code_dir = self.shell_directory(project)
        self._open_shell(project, directory, what, code_dir)

    def a_ticket_shell(self) -> None:
        """Ticket > Shell in its files: the selected ticket's worktree, or
        the workspace, saying why, when it has no files of its own."""
        project, ticket = self.project(), self.ticket()
        assert project is not None and ticket is not None
        with self.ws.lock:
            tree = self._own_work(project, ticket.id)
            if not tree and ticket.column == model.CANCELLED and \
                    os.path.isdir(project.worktree_dir(ticket.id)):
                tree = project.worktree_dir(ticket.id)    # kept (DB-062)
            if tree:
                directory, what, code_dir = (
                    tree, self._own_work_label(ticket), tree)
            else:
                why = ("it is Done, and its work is merged here"
                       if ticket.column == model.DONE else
                       self._cancelled_work(project, ticket.id)
                       if ticket.column == model.CANCELLED else
                       "nothing has been built for it yet")
                directory, code_dir = self._workspace(project), ""
                what = (f"the workspace: {ticket.id} has no files of its "
                        f"own ({why})")
        self._open_shell(project, directory, what, code_dir)

    @staticmethod
    def _cancelled_work(project: Project, ticket_id: str) -> str:
        """Where the work of a cancelled ticket with no worktree is."""
        names = branches.unmerged_work(project.workspace_dir, ticket_id)
        if not names:
            return "it was cancelled, and nothing of it was kept"
        return (f"it was cancelled; its work is on the "
                f"branch{'es' if len(names) > 1 else ''} "
                + " and ".join(names))

    def _open_shell(self, project: Project, directory: str, what: str,
                    code_dir: str) -> None:
        shell = os.environ.get("SHELL") or "/bin/sh"
        code, error = self.outside(
            [shell], cwd=directory, env=self._child_env(project, code_dir),
            banner=f"yardarm: a shell in {directory}\n"
                   + (f"-- {what}.\n" if what else "")
                   + "Type exit (or Ctrl-D) to go back to yardarm. The "
                     "agents keep working meanwhile.\n")
        if error:
            dialogs.message(self.stdscr, "Shell",
                            f"Could not run {shell}: {error}", error=True)
            return
        self.say(f"Back from the shell in {directory}.")

    def shell_directory(self, project: Project) -> Tuple[str, str, str]:
        """Where the shell starts: (directory, what it is, the code it works
        on for ``YARDARM_WORKSPACE``, empty for the workspace).

        The directory the Files view is showing, if it is; else the worktree
        of the ticket in view while it is not Done, since its work is only
        there until it is merged; else the project's workspace.
        """
        here = getattr(self.view, "directory", None)
        if isinstance(here, str) and os.path.isdir(here):
            return here, "", ""
        ticket = self.ticket()
        if ticket is not None:
            tree = self._own_work(project, ticket.id)
            if tree:
                return tree, self._own_work_label(ticket), tree
        return self._workspace(project), "", ""

    @staticmethod
    def _own_work(project: Project, ticket_id: str) -> str:
        """The worktree that holds a ticket's work while it is not Done, or
        "" when there is none (git off, not started, or Done and merged)."""
        found = project.tickets.get(ticket_id)
        path = project.worktree_dir(ticket_id)
        if found is None or found.column in model.FINISHED_COLUMNS \
                or not os.path.isdir(path):
            return ""
        return path

    @staticmethod
    def _own_work_label(ticket: Ticket) -> str:
        if ticket.column == model.CANCELLED:
            return f"{ticket.id}'s own work, kept when it was cancelled"
        return (f"{ticket.id}'s own work "
                f"({model.column_title(ticket.column)}, not Done yet)")

    def run_places(self, project: Project
                   ) -> List[Tuple[str, str, str, str]]:
        """Where the project can be run, the default first: (key, what it
        is, the choice's label, directory).

        A ticket that is not Done has its work only in its own worktree, on
        its own branch, until it is merged into the workspace.  So the
        ticket in view comes first when it has one; then the ticket whose
        run said how to start the project, which wrote the files that
        command names; then the workspace, which holds what is Done.
        """
        places: List[Tuple[str, str, str, str]] = []
        wanted: List[str] = []
        ticket = self.ticket()
        if ticket is not None:
            wanted.append(ticket.id)
        if project.run_from and project.run_from not in wanted:
            wanted.append(project.run_from)
        for ticket_id in wanted:
            path = self._own_work(project, ticket_id)
            if not path:
                continue
            places.append(("r" if not places else "t",
                           self._own_work_label(project.tickets[ticket_id]),
                           f"Run {ticket_id}'s work instead", path))
        places.append(("r" if not places else "w",
                       "the workspace: what is Done",
                       "Run the workspace instead (what is Done)",
                       project.workspace_dir))
        return places

    def a_run(self) -> None:
        project = self.project()
        assert project is not None
        with self.ws.lock:
            # Each place with the command its own files support (DB-061).
            places = [(place, found) for place in self.run_places(project)
                      for found in [self._command_in(project, place[3])]
                      if found is not None]
        if not places:
            self._no_run_command(project)
            return
        (_key, where, _label, directory), found = places[0]
        options = [("r", "Run it", directory)]
        commands = {directory: found.command}
        for (key, _what, label, path), other in places[1:]:
            if other.command != found.command:
                label += f": {truncate(other.command, 40)}"
            options.append((key, label, path))
            commands[path] = other.command
        options += [("c", "Change the command...", ""),
                    ("a", "Ask the agent how to start it", "")]
        choice = dialogs.menu(
            self.stdscr, f"Run {project.name}",
            [label for _key, label, _path in options],
            keys=[key for key, _label, _path in options],
            text=f"$ {found.command}\n\nFrom {found.why}.\nRuns in "
                 f"{directory}\n-- {where}.")
        if choice is None:
            return
        key, _label, path = options[choice]
        if key == "c":
            self.a_run_command()
        elif key == "a":
            self._ask_how_to_run(project)
        else:
            self.run_project(project, commands[path], path)

    @staticmethod
    def _command_in(project: Project,
                    directory: str) -> Optional[launch.RunCommand]:
        """How to start the project in ``directory``, one of its places."""
        for ticket in project.tickets.values():
            if directory == project.worktree_dir(ticket.id):
                return launch.resolve_ticket(project, ticket, directory)
        return launch.resolve_merged(project, directory)

    def run_project(self, project: Project, command: str,
                    directory: str = "") -> None:
        """Run ``command`` on the terminal in ``directory`` (a ticket's
        worktree), or in the project's workspace."""
        if not directory or directory == project.workspace_dir:
            directory = self._workspace(project)
        code, error = self.outside(
            [RUN_SHELL, "-c", command], cwd=directory,
            env=self._child_env(project, directory), pause=True,
            banner=f"yardarm: running {project.name}\n  $ {command}\n"
                   f"  in {directory}\n  Ctrl-C stops it.\n")
        said = f"could not start: {error}" if error else f"exit status {code}"
        with self.ws.lock:
            project.log("", LOG_EVENT, f"Ran {command}: {said}")
        self.say(f"{project.name}: {command} -- {said}.")

    def _no_run_command(self, project: Project) -> None:
        if self.engine.launching(project):
            self.say("The agent is still finding how to start it; x again "
                     "once it has answered (l shows the log).")
            return
        choice = dialogs.menu(
            self.stdscr, f"Run {project.name}",
            ["Ask the agent how to start it", "Type the command myself..."],
            keys=["a", "t"],
            text="No agent has said how to start it yet, and nothing in its\n"
                 "workspace looks like a program yardarm knows.")
        if choice == 0:
            self._ask_how_to_run(project)
        elif choice == 1:
            self.a_run_command()

    def _ask_how_to_run(self, project: Project) -> None:
        if not self.engine.launch(project):
            self.say("The agent is already finding how to start it.")
            return
        agent = self.settings.profile(project.agent).name
        self.say(f"Asking {agent} how to start {project.name}; x runs it once "
                 f"it has answered.")

    def a_run_command(self) -> None:
        project = self.project()
        assert project is not None
        with self.ws.lock:
            found = launch.resolve(project)
            agents = project.run_command
        notes = ["It runs with /bin/sh in the project's workspace, or in",
                 "a ticket's own folder while that ticket is not Done.",
                 "Blank: use the agent's command, or yardarm's guess."]
        if agents:
            notes.insert(0, f"The agent's: {agents}")
        answer = dialogs.prompt(
            self.stdscr, f"Run command {theme.glyph('dot')} {project.name}",
            "Command that starts the project:",
            default=project.run_override or (found.command if found else ""),
            notes=notes)
        if answer is None:
            return
        answer = answer.strip()
        if answer == (project.run_override
                      or (found.command if found else "")):
            return                                # left as it was offered
        with self.ws.lock:
            project.set_run_override(answer)
        self.say(f"x now runs: {answer}" if answer else
                 "Your command is cleared; x uses the agent's, or a guess.")

    def a_check_command(self) -> None:
        """The owner's own command for the project's checks."""
        project = self.project()
        assert project is not None
        with self.ws.lock:
            agents = project.check_command
            mine = project.check_override
        notes = ["yardarm runs it with /bin/sh in the ticket's own folder",
                 "after every tester's PASS, and sends the ticket back if",
                 "it fails. Several: join them with &&.",
                 "Blank: use the agent's command (YARDARM-CHECK:)."]
        if agents:
            notes.insert(0, f"The agent's: {agents}")
        answer = dialogs.prompt(
            self.stdscr, f"Check command {theme.glyph('dot')} {project.name}",
            "Command that runs the project's checks:",
            default=mine or agents, notes=notes)
        if answer is None:
            return
        answer = answer.strip()
        if answer == (mine or agents):
            return                                # left as it was offered
        with self.ws.lock:
            project.set_check_override(answer)
        if answer:
            self.say(f"After every PASS, yardarm runs: {answer}")
        elif agents:
            self.say(f"Your command is cleared; the agent's is used: {agents}")
        else:
            self.say("Your command is cleared; no checks run until an agent "
                     "gives one.")

    # -- files ----------------------------------------------------------------------
    def a_files(self) -> None:
        project = self.project()
        assert project is not None
        if isinstance(self.view, FilesView) and self.view.project is project:
            return
        self.views.append(FilesView(project))

    def _file_here(self) -> Optional[str]:
        """The file the view is on; None, having said why, when none."""
        view = self.view
        if isinstance(view, FileView):
            return view.path
        if isinstance(view, FilesView):
            path = view.selected_file()
            if path is None:
                self.say("That is a directory: Enter opens it. Choose a "
                         "file.")
            return path
        self.say("Choose a file in the Files view (F) first.")
        return None

    def a_view_file(self) -> None:
        project = self.project()
        assert project is not None
        view = self.view
        if isinstance(view, FilesView):
            entry = view.selected()
            if entry is not None and entry.is_dir:
                view.open(self)
                return
        path = self._file_here()
        if path is None:
            return
        if not isinstance(self.view, FileView):
            self.views.append(FileView(project, path))

    def a_edit_file(self) -> None:
        project = self.project()
        assert project is not None
        path = self._file_here()
        if path is None:
            return
        rel = os.path.relpath(path, os.path.dirname(project.path))
        argv = self._external_editor()
        if argv:
            if not self._run_editor(argv, path):
                return
            self._after_file_edit(project, path, f"Back from editing {rel}.")
            return
        try:
            text, newline = files.load_for_edit(path)
        except files.EditRefused as exc:
            dialogs.message(self.stdscr, "Edit file",
                            f"The built-in editor cannot edit {rel}:\n{exc}",
                            error=True)
            return
        uses_tabs = any(line.startswith("\t") for line in text.split("\n"))
        edited = textedit.edit_text(
            self.stdscr, rel, text,
            f"F2 or Ctrl-S saves to {path}. Esc leaves it as it was.",
            tab="\t" if uses_tabs else textedit.TAB)
        if edited is None or edited == text:
            return
        try:
            files.save_text(path, edited, newline)
        except OSError as exc:
            dialogs.message(self.stdscr, "Edit file",
                            f"Could not save {rel}: {exc.strerror or exc}",
                            error=True)
            return
        self._after_file_edit(project, path, f"Saved {rel}.")

    def _after_file_edit(self, project: Project, path: str, said: str) -> None:
        """A file was edited: re-read the project if it was one of its own
        records, so the board shows what the file now says."""
        records = (os.path.abspath(project.project_file),
                   os.path.abspath(project.tickets_dir) + os.sep)
        where = os.path.abspath(path)
        if where == records[0] or where.startswith(records[1]):
            with self.ws.lock:
                project.load()
            said += " The project was read again."
        with self.ws.lock:
            project.log("", LOG_EVENT,
                        f"File edited: {os.path.relpath(path, project.path)}")
        self.say(said)

    # -- tickets ------------------------------------------------------------------
    def a_new_ticket(self) -> None:
        project = self.project()
        assert project is not None
        title = dialogs.prompt(self.stdscr, f"New ticket {theme.glyph('dot')} {project.name}",
                               "Title -- what should be done, in a few "
                               "words:")
        if not title or not title.strip():
            return
        description = textedit.edit_text(self.stdscr,
                                         f"New ticket: {title.strip()}", "",
                                         DESCRIPTION_HINT)
        if description is None:
            if not dialogs.confirm(self.stdscr, "New ticket",
                                   "Create the ticket without a "
                                   "description?"):
                return
            description = ""
        choice = dialogs.menu(self.stdscr, "Priority",
                              ["Normal", "High", "Low"], keys=["n", "h", "l"])
        priority = ["normal", "high", "low"][choice or 0]
        with self.ws.lock:
            ticket = project.new_ticket(title, description, priority)
        self.engine.wake()
        board = self.view if isinstance(self.view, BoardView) else None
        if board is not None:
            with self.ws.lock:
                board.select(ticket.id)
        when = "next" if project.state == model.RUNNING else \
            "once you start the project (s)"
        self.say(f"{ticket.id} is in the Backlog. Its design document is "
                 f"written {when}.")

    def a_edit_ticket(self) -> None:
        project, ticket = self.project(), self.ticket()
        assert project is not None and ticket is not None
        title = dialogs.prompt(self.stdscr, f"Edit {ticket.id}", "Title:",
                               default=ticket.title)
        if title is None:
            return
        description = textedit.edit_text(self.stdscr,
                                         f"{ticket.id} description",
                                         ticket.description, DESCRIPTION_HINT)
        if description is None:
            description = ticket.description
        order = list(model.PRIORITIES)
        choice = dialogs.menu(self.stdscr, "Priority",
                              [p.capitalize() for p in order],
                              start=order.index(ticket.priority))
        priority = ticket.priority if choice is None else order[choice]
        self.engine.edit_ticket(project, ticket, title, description, priority)
        needs = dialogs.prompt(
            self.stdscr, f"{ticket.id} depends on",
            "Tickets that must be Done before it can start:",
            default=" ".join(ticket.depends_on),
            notes=["Their ids, such as " + f"{project.key}-001; blank for "
                   "none.",
                   "Until they are Done it waits in Blocked, and comes back "
                   "by itself."])
        if needs is None:
            self.say(f"{ticket.id} saved.")
            return
        left_out = self.engine.set_dependencies(
            project, ticket, re.split(r"[\s,;]+", needs))
        if left_out:
            self.say(f"{ticket.id} saved; left out: {'; '.join(left_out)}.")
        else:
            self.say(f"{ticket.id} saved.")

    def a_design_field(self) -> None:
        project, ticket = self.project(), self.ticket()
        assert project is not None and ticket is not None
        if self._in_trials(ticket, "keeps its design"):
            return
        labels = []
        for spec in model.DESIGN_FIELDS:
            problems = model.field_problems(spec, ticket.design.get(spec.key))
            mark = theme.glyph("cross") if problems else theme.glyph("check")
            labels.append(f"{mark} {spec.title}")
        choice = dialogs.menu(self.stdscr, f"{ticket.id} design field", labels,
                              text="Which field of the design document?")
        if choice is None:
            return
        spec = model.DESIGN_FIELDS[choice]
        value = ticket.design.get(spec.key)
        if spec.kind == "list":
            current = "\n".join(f"- {item}" for item in model.as_items(value))
            bar = (f"One item per line; at least {spec.min_items}, each "
                   f"{spec.item_chars}+ characters.") if spec.min_items \
                else "One item per line."
        else:
            current = model.as_text(value)
            bar = f"At least {spec.min_chars} characters."
        text = textedit.edit_text(self.stdscr, f"{ticket.id}: {spec.title}",
                                  current, f"{spec.guidance} {bar}")
        if text is None:
            return
        problems = self.engine.set_design_field(project, ticket, spec.key,
                                                text)
        if problems:
            self.say(f"{spec.title} saved. {plural(len(problems), 'gap')} "
                     f"left: {problems[0]}")
        else:
            self.say(f"{spec.title} saved. The design document is complete.")

    def a_note(self) -> None:
        project, ticket = self.project(), self.ticket()
        assert project is not None and ticket is not None
        text = textedit.edit_text(self.stdscr, f"Note on {ticket.id}", "",
                                  NOTE_HINT)
        if not text or not text.strip():
            return
        with self.ws.lock:
            project.note(ticket, text)
        self.say(f"Note added to {ticket.id}.")

    def a_comment(self) -> None:
        project, ticket = self.project(), self.ticket()
        assert project is not None and ticket is not None
        text = textedit.edit_text(self.stdscr, f"Comment on {ticket.id}", "",
                                  COMMENT_HINT)
        if not text or not text.strip():
            return
        with self.ws.lock:
            project.comment(ticket, model.AUTHOR_HUMAN, text)
        self.say(f"Comment added to {ticket.id}.")
        if ticket.column not in model.HUMAN_COLUMNS:
            return
        here = model.column_title(ticket.column)
        choice = dialogs.menu(
            self.stdscr, "And now?",
            [f"Leave it in {here}",
             "Back to In Process, to act on the comment",
             "Back to the Backlog"],
            keys=["l", "i", "b"],
            text=f"{ticket.id} is in {here}.")
        target = {1: model.IN_PROCESS, 2: model.BACKLOG}.get(choice or 0)
        if target:
            self._move_to(project, ticket, target)

    def _move_to(self, project: Project, ticket: Ticket, column: str) -> None:
        if column == ticket.column:
            return
        if not self.engine.may_move(ticket, column) and self._in_trials(
                ticket, f"cannot go to {model.column_title(column)}"):
            return
        task = self.engine.task_for(project, ticket.id)
        if task is not None and not task.discard:
            verb = model.STAGE_VERBS.get(task.stage, task.stage)
            if not dialogs.confirm(
                    self.stdscr, "Move ticket",
                    f"An agent is {verb} {ticket.id} right now.\n"
                    f"Stop that run and move the ticket to "
                    f"{model.column_title(column)}?"):
                return
        self.engine.move_ticket(project, ticket, column)
        board = self._board()
        if board is not None and board.project is project:
            with self.ws.lock:
                board.select(ticket.id)
        self.say(f"{ticket.id} moved to {model.column_title(column)}.")

    def a_move(self) -> None:
        project, ticket = self.project(), self.ticket()
        assert project is not None and ticket is not None
        labels = [title + ("  (here)" if key == ticket.column else "")
                  for key, title in model.ALL_COLUMNS]
        choice = dialogs.menu(self.stdscr, f"Move {ticket.id}", labels,
                              keys=["b", "i", "t", "r", "x", "d", "c"],
                              start=model.ALL_COLUMN_KEYS.index(ticket.column))
        if choice is None:
            return
        self._move_to(project, ticket, model.ALL_COLUMN_KEYS[choice])

    def a_shift(self, step: int) -> None:
        project, ticket = self.project(), self.ticket()
        assert project is not None and ticket is not None
        index = model.COLUMN_KEYS.index(model.lane(ticket.column)) + step
        if not 0 <= index < len(model.COLUMN_KEYS):
            return
        self._move_to(project, ticket, model.COLUMN_KEYS[index])

    def a_done(self) -> None:
        project, ticket = self.project(), self.ticket()
        assert project is not None and ticket is not None
        if ticket.column != model.REVIEW:
            self.say("Only a ticket in Review is marked done; m moves a "
                     "ticket to any column.")
            return
        self._move_to(project, ticket, model.DONE)

    def a_hold(self) -> None:
        """Stop one ticket, or let it carry on: the rest of the project
        keeps working either way."""
        project, ticket = self.project(), self.ticket()
        assert project is not None and ticket is not None
        if ticket.held:
            self.engine.hold_ticket(project, ticket, False)
            later = "" if project.state == model.RUNNING else \
                " once the project runs (s starts it)"
            self.say(f"{ticket.id} released: it is worked on again{later}.")
            return
        if ticket.column not in model.WORK_COLUMNS + (model.REVIEW,):
            here = model.column_title(ticket.column)
            self.say(f"{ticket.id} is in {here}: nothing is working on it, "
                     f"so there is nothing to hold.")
            return
        task = self.engine.task_for(project, ticket.id)
        if task is not None and not task.discard:
            verb = model.STAGE_VERBS.get(task.stage, task.stage)
            if not dialogs.confirm(
                    self.stdscr, "Hold ticket",
                    f"An agent is {verb} {ticket.id} right now.\n"
                    f"Stop that run and hold the ticket where it is?\n\n"
                    f"The project's other tickets carry on; h releases it."):
                return
        stopped = self.engine.hold_ticket(project, ticket, True)
        self.say(f"{ticket.id} held"
                 + ("; its run was stopped" if stopped else "")
                 + ". No run starts on it until h releases it.")

    def a_retry_now(self) -> None:
        """Try a ticket waiting out a retry now, not when its wait is up."""
        project, ticket = self.project(), self.ticket()
        assert project is not None and ticket is not None
        if self.engine.task_for(project, ticket.id) is not None:
            self.say(f"{ticket.id} is being worked on now: nothing to retry.")
            return
        cleared = self.engine.retry_now(project, ticket)
        if not cleared:
            self.say(f"{ticket.id} is not waiting to retry.")
            return
        later = "" if project.state == model.RUNNING else \
            " once the project runs (s starts it)"
        held = " It is held: h releases it." if ticket.held else ""
        self.say(f"{ticket.id}: cleared {cleared}; it is tried again "
                 f"now{later}.{held}")

    def a_cancel(self) -> None:
        """Put a ticket aside: never worked on, never merged, kept."""
        project, ticket = self.project(), self.ticket()
        assert project is not None and ticket is not None
        if ticket.column == model.CANCELLED:
            self.say(f"{ticket.id} is already cancelled; m moves it back.")
            return
        if ticket.column == model.DONE:
            self.say(f"{ticket.id} is Done and its work merged; undoing it "
                     f"is a new ticket.")
            return
        task = self.engine.task_for(project, ticket.id)
        running = ""
        if task is not None and not task.discard:
            verb = model.STAGE_VERBS.get(task.stage, task.stage)
            running = f"An agent is {verb} it right now; that run stops.\n"
        kept = "Its record, branch and worktree are kept" \
            if self.settings.git else "Its record is kept"
        if not dialogs.confirm(
                self.stdscr, "Cancel ticket",
                f"Cancel {ticket.id}, {truncate(ticket.title, 44)}?\n\n"
                f"{running}It is never worked on again, and nothing of it is "
                f"merged.\n{kept}: m moves it back."):
            return
        self.engine.move_ticket(project, ticket, model.CANCELLED)
        board = self._board()
        if board is not None and board.project is project:
            with self.ws.lock:
                board.select(ticket.id)
        self.say(f"{ticket.id} cancelled; m moves it back.")

    def a_priority(self) -> None:
        project, ticket = self.project(), self.ticket()
        assert project is not None and ticket is not None
        order = list(model.PRIORITIES)
        choice = dialogs.menu(self.stdscr, f"{ticket.id} priority",
                              [p.capitalize() for p in order],
                              keys=["h", "n", "l"],
                              start=order.index(ticket.priority))
        if choice is not None:
            self.engine.set_priority(project, ticket, order[choice])

    def a_bump(self, step: int) -> None:
        project, ticket = self.project(), self.ticket()
        assert project is not None and ticket is not None
        order = list(model.PRIORITIES)
        index = max(0, min(len(order) - 1,
                           order.index(ticket.priority) + step))
        self.engine.set_priority(project, ticket, order[index])
        board = self._board()
        if board is not None:
            with self.ws.lock:
                board.select(ticket.id)
        self.say(f"{ticket.id}: {order[index]} priority.")

    def a_redesign(self) -> None:
        project, ticket = self.project(), self.ticket()
        assert project is not None and ticket is not None
        if self._in_trials(ticket, "cannot be redesigned"):
            return
        if not dialogs.confirm(
                self.stdscr, "Redesign",
                f"Send {ticket.id} back through the design stage?\n"
                "The current design is kept as the draft to improve,\n"
                "with your latest notes and comments."):
            return
        self.engine.redesign(project, ticket)
        if ticket.column in model.WORK_COLUMNS:
            self.say(f"{ticket.id} will be redesigned next.")
        else:
            self.say(f"{ticket.id} is redesigned once it is back in the "
                     f"Backlog.")

    def a_output(self) -> None:
        project, ticket = self.project(), self.ticket()
        assert project is not None and ticket is not None
        with self.ws.lock:
            found = [(run, trials.side(e) if e is not ticket else "")
                     for e in [ticket, *trials.every(project, ticket)]
                     for run in reversed(e.runs) if run.get("log")]
        found.sort(key=lambda item: -float(item[0].get("started") or 0))
        runs = [run for run, _ in found]
        if not runs:
            self.say(f"No agent has worked on {ticket.id} yet.")
            return
        index = 0
        if len(runs) > 1:
            labels = [f"{who}#{run.get('n')}  {run_stage(run):<10}"
                      f"{run.get('agent', ''):<8}{run.get('outcome', '')}"
                      for run, who in found]
            choice = dialogs.menu(self.stdscr, f"{ticket.id} runs", labels)
            if choice is None:
                return
            index = choice
        run = runs[index]
        path = os.path.join(project.path, str(run.get("log")))
        dot = theme.glyph("dot")
        self.views.append(RunLogView(
            project, ticket.id, path,
            f"{ticket.id} {dot} run #{run.get('n')} {dot} {run_stage(run)}"))


# ---------------------------------------------------------------------------
# Starting up
# ---------------------------------------------------------------------------

def _main(stdscr, workspace: Workspace, engine: Engine,
          settings: Settings, notes: Optional[List[str]] = None) -> None:
    if curses.has_colors():
        curses.start_color()
        try:
            curses.use_default_colors()
        except curses.error:
            pass
    stdscr.keypad(True)
    if "ESCDELAY" not in os.environ:
        try:
            curses.set_escdelay(ESCDELAY_MS)
        except (curses.error, AttributeError):
            pass
    # Raw mode: flow control would otherwise eat Ctrl-S, the editor's save.
    curses.raw()
    app = App(stdscr, workspace, engine, settings)
    if notes:
        app.say("; ".join(notes))
    settings.scheme = app.apply_scheme(settings.scheme)
    app.run()


def _held(signum, frame) -> None:
    """A signal meant for a program yardarm is running: nothing to do."""


def _exit_on_signal(signum, frame) -> None:
    raise SystemExit(128 + signum)


def ollama_cloud_cli(model: str) -> int:
    """``yardarm --ollama-cloud [MODEL]``: the setup, on the terminal."""
    import getpass
    config.ensure_config()
    model = model or ollamacloud.DEFAULT_MODEL
    key = ollamacloud.clean_key(os.environ.get("OLLAMA_API_KEY", "")) \
        or ollamacloud.saved_key()
    if not key:
        if not sys.stdin.isatty():
            print(f"yardarm: no Ollama API key: set OLLAMA_API_KEY, or "
                  f"save it in {ollamacloud.key_path()} (make one at "
                  f"{ollamacloud.KEYS_PAGE})", file=sys.stderr)
            return 1
        key = getpass.getpass(f"Ollama API key (from "
                              f"{ollamacloud.KEYS_PAGE}): ")
    print(f"Asking {model} in Ollama's cloud for a reply...")
    try:
        outcome = ollamacloud.setup(model, key, make_default=True)
    except ollamacloud.CloudError as exc:
        print(f"yardarm: {exc} Nothing was changed.", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("\nStopped; nothing was changed.", file=sys.stderr)
        return 130
    print(f"{outcome.model} answered: {outcome.reply[:40]!r}")
    print(f"Agent 'ollama-cloud' is in {config.config_path()} and is now the "
          f"default agent; the key is in {ollamacloud.key_path()}. A yardarm "
          f"already running takes it up with ≡ > Settings file (save it) or "
          f"a restart.")
    return 0


def gemini_cli(model: str) -> int:
    """``yardarm --gemini [MODEL]``: the setup, on the terminal."""
    import getpass
    config.ensure_config()
    key = gemini.clean_key(os.environ.get(gemini.KEY_ENV, "")) \
        or gemini.saved_key()
    if not key:
        if not sys.stdin.isatty():
            print(f"yardarm: no Gemini API key: set {gemini.KEY_ENV}, or "
                  f"save it in {gemini.key_path()} (make one at "
                  f"{gemini.KEYS_PAGE})", file=sys.stderr)
            return 1
        key = getpass.getpass(f"Gemini API key (from {gemini.KEYS_PAGE}): ")
    try:
        if not model:
            names = gemini.models(key)
            model = names[0] if names else gemini.FALLBACK_MODEL
        print(f"Asking {model} for a reply...")
        outcome = gemini.setup(model, key, make_default=True)
    except gemini.GeminiError as exc:
        print(f"yardarm: {exc} Nothing was changed.", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("\nStopped; nothing was changed.", file=sys.stderr)
        return 130
    print(f"{outcome.model} answered: {outcome.reply[:40]!r}")
    print(f"Agent 'gemini' is in {config.config_path()} and is now the "
          f"default agent; the key is in {gemini.key_path()}. A yardarm "
          f"already running takes it up with ≡ > Settings file (save it) or "
          f"a restart.")
    return 0


def agy_cli(model: str) -> int:
    """``yardarm --agy [MODEL]``: the setup, on the terminal."""
    config.ensure_config()
    print(f"Asking agy{f' ({model})' if model else ''} for a reply...")
    try:
        outcome = agy.setup(model, make_default=True)
    except agy.AgyError as exc:
        print(f"yardarm: {exc} Nothing was changed.", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("\nStopped; nothing was changed.", file=sys.stderr)
        return 130
    print(f"agy answered: {outcome.reply[:40]!r}")
    print(f"Agent 'agy' is in {config.config_path()} and is now the default "
          f"agent. A yardarm already running takes it up with ≡ > Settings "
          f"file (save it) or a restart.")
    return 0


def local_model_cli(name: str) -> int:
    """``yardarm --local-model [MODEL]``: the setup, on the terminal."""
    config.ensure_config()
    try:
        localmodel.check_running()
        total = localmodel.memory()
        found = localmodel.models()
        if not name:
            best = localmodel.recommended(found, total)
            if best is None:
                print("yardarm: Ollama has no model that can call tools; "
                      "pull one (for example `ollama pull qwen3:8b`) and "
                      "try again.", file=sys.stderr)
                return 1
            name = best.name
        chosen = next((m for m in found if m.name == name), None)
        if chosen is not None:
            print(localmodel.advice(chosen, total))
        print(f"Loading {name} and asking it for a reply (the first load "
              f"can take minutes)...")
        outcome = localmodel.setup(name, make_default=True)
    except localmodel.LocalError as exc:
        print(f"yardarm: {exc} Nothing was changed.", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("\nStopped; nothing was changed.", file=sys.stderr)
        return 130
    print(f"{outcome.copy} answered: {outcome.reply[:40]!r}")
    print(f"Agent 'local' is in {config.config_path()} and is now the "
          f"default agent. Ollama must be running whenever it works. A "
          f"yardarm already running takes it up with ≡ > Settings file "
          f"(save it) or a restart.")
    print(localmodel.OLLAMA_TIPS)
    return 0


def main(argv: List[str] | None = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(
        prog="yardarm",
        description="A Turbo Vision board that runs coding agents (codex, or "
                    "Claude Code) in the background on your projects' "
                    "tickets.")
    parser.add_argument("--root", metavar="DIR",
                        help="where the projects live (default: the "
                             "[workspace] root setting, "
                             f"{config.DEFAULT_ROOT})")
    parser.add_argument("--agent", metavar="NAME",
                        help="the default agent for this session: codex, "
                             "claude, or an [agent:NAME] from the settings")
    parser.add_argument("--ollama-cloud", nargs="?", const="",
                        metavar="MODEL",
                        help="set up the agent 'ollama-cloud', Claude Code on "
                             "a model in Ollama's cloud (default "
                             f"{ollamacloud.DEFAULT_MODEL}), make it the "
                             "default agent, and exit; the API key comes "
                             "from $OLLAMA_API_KEY, the saved key, or is "
                             "asked for")
    parser.add_argument("--gemini", nargs="?", const="", metavar="MODEL",
                        help="set up the agent 'gemini', Google's Gemini CLI "
                             "on a Gemini model (default: the newest Pro "
                             "model your key can use), make it the default "
                             "agent, and exit; the API key comes from "
                             f"${gemini.KEY_ENV}, the saved key, or is "
                             "asked for")
    parser.add_argument("--agy", nargs="?", const="", metavar="MODEL",
                        help="set up the agent 'agy', Google's Antigravity "
                             "CLI signed in with your Google account (agy "
                             "login first; default: agy's own choice of "
                             "model), make it the default agent, and exit")
    parser.add_argument("--local-model", nargs="?", const="",
                        metavar="MODEL",
                        help="set up the agent 'local', Claude Code on a "
                             "model the local Ollama has pulled (default: "
                             "the largest that can call tools and fits this "
                             "machine), make it the default agent, and exit")
    parser.add_argument("-V", "--version", action="version",
                        version=f"%(prog)s {__version__}")
    args = parser.parse_args(argv)
    if args.ollama_cloud is not None:
        return ollama_cloud_cli(args.ollama_cloud)
    if args.gemini is not None:
        return gemini_cli(args.gemini)
    if args.agy is not None:
        return agy_cli(args.agy)
    if args.local_model is not None:
        return local_model_cli(args.local_model)

    # yardarm was called dropbuild: its folders move to yardarm's names.
    notes = oldnames.move_from_dropbuild(root_given=bool(args.root))
    config.ensure_config()
    settings = config.load()
    if args.root:
        settings.root = args.root
    if args.agent:
        if args.agent not in settings.profiles:
            parser.error(f"no agent called {args.agent!r}; known: "
                         + ", ".join(sorted(settings.profiles)))
        settings.agent = args.agent

    workspace = Workspace(settings.root_path)
    try:
        workspace.acquire()
    except InstanceLocked:
        print(f"yardarm is already running on {workspace.root}",
              file=sys.stderr)
        return 1
    except OSError as exc:
        print(f"yardarm: cannot use {workspace.root}: {exc}",
              file=sys.stderr)
        return 1
    workspace.load()
    for project in workspace.projects.values():
        for note in notes:
            project.log("", LOG_EVENT, note)
    engine = Engine(workspace, settings)

    try:
        locale.setlocale(locale.LC_ALL, "")
    except locale.Error:
        pass
    for sig in (signal.SIGTERM, signal.SIGHUP):
        signal.signal(sig, _exit_on_signal)
    engine.start()
    try:
        curses.wrapper(_main, workspace, engine, settings, notes)
    except KeyboardInterrupt:
        pass
    finally:
        engine.shutdown()
        workspace.release()
    return 0
