# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Martin J. Gallagher
"""The screens: the projects and their activity, a project's board, one
ticket, the logs, and a project's files.

Each view draws itself into the desktop -- the rectangle between the menu
bar and the hint line -- as one or more Turbo Vision windows, answers the
keys that are its own, and names the F-keys the key bar shows for it.  What
a key *does* to a project or a ticket is an action of the application
(:mod:`yardarm.app`), so the menu bar, the F-keys and the letters all
reach the same code.

Views read the projects under the workspace's lock, briefly, every time they
draw: the engine changes tickets from its own threads, and the screen is
redrawn twice a second to keep up with it.
"""

from __future__ import annotations

import curses
import os
import time
from typing import TYPE_CHECKING, Any, Dict, List, Optional, Tuple

from . import files, manualsizes, model, scorecard, theme, trials
from .model import Ticket
from .store import LOG_AGENT, LOG_ERROR, LOG_EVENT, LOG_OK, LogLine, Project
from .agent import Usage
from .util import ago, duration, ljust, plural, rjust, short_time, stamp, \
    tokens, truncate, wrap

if TYPE_CHECKING:                                     # pragma: no cover
    from .app import App

#: One run of text in a row of a document: (text, role).
Seg = Tuple[str, str]
def run_stage(run: Dict[str, Any]) -> str:
    """A run's stage, with which tester it was of a fanned-out test:
    ``test 2/3``."""
    stage = str(run.get("stage", "?"))
    if run.get("parts"):
        stage += f" {run.get('part', '?')}/{run.get('parts')}"
    return stage


#: A row of a document: its runs, left to right.
DocRow = List[Seg]

LOG_ROLES = {LOG_EVENT: "logevent", LOG_AGENT: "logagent",
             LOG_ERROR: "logerror", LOG_OK: "logok"}

KEYS_UP = (curses.KEY_UP, ord("k"))
KEYS_DOWN = (curses.KEY_DOWN, ord("j"))


def paint_row(win, y: int, x: int, width: int, row: DocRow,
              fill_role: str = "panel") -> None:
    """Paint a row's runs from ``x``, clipped to ``width``, the rest filled."""
    col = 0
    for text, role in row:
        if col >= width:
            break
        piece = text[: width - col]
        theme.paint(win, y, x + col, piece, role)
        col += len(piece)
    if col < width:
        theme.fill(win, y, x + col, width - col, fill_role)


def window(win, y: int, x: int, h: int, w: int, title: str, active: bool,
           footer: str = "") -> None:
    """A Turbo Vision window: framed, its inside cleared to the panel colour."""
    for row in range(y + 1, y + h - 1):
        theme.fill(win, row, x + 1, w - 2, "panel")
    theme.frame(win, y, x, h, w, "frame" if active else "framenc",
                title=title, title_role="title" if active else "titlenc",
                double=active, close=active, footer=footer,
                footer_role="title" if active else "titlenc")


def state_label(project: Project) -> Tuple[str, str]:
    if project.state == model.RUNNING:
        return f"{theme.glyph('run')} Running", "running"
    return f"{theme.glyph('pause')} Paused", "paused"


# ---------------------------------------------------------------------------
# Log lines
# ---------------------------------------------------------------------------

class LogPane:
    """A scrolling view of a project's running log.

    It follows the end of the log while ``top`` is None; scrolling up stops
    it there, and End (or scrolling back to the bottom) follows again.
    """

    TICKET_W = 7

    def __init__(self, ticket: str = "") -> None:
        self.top: Optional[int] = None
        self.ticket = ticket

    def lines(self, app: "App", project: Project) -> List[LogLine]:
        lines = project.log_snapshot()
        if app.events_only:
            lines = [line for line in lines if line.kind != LOG_AGENT]
        if self.ticket:
            wanted = {self.ticket} | {e.id for e in project.entrants.values()
                                      if e.trial_of == self.ticket}
            lines = [line for line in lines if line.ticket in wanted]
        return lines

    def rows(self, lines: List[LogLine], width: int,
             wrap_lines: bool) -> List[DocRow]:
        out: List[DocRow] = []
        lead = 9 + self.TICKET_W + 1
        text_w = max(1, width - lead)
        for line in lines:
            role = LOG_ROLES.get(line.kind, "logagent")
            when = time.strftime("%H:%M:%S", time.localtime(line.when))
            tag = ljust("" if line.ticket == "-" else line.ticket,
                        self.TICKET_W)
            text = line.text
            if line.kind == LOG_AGENT:
                text = "  " + text
            chunks = [text[i:i + text_w] for i in range(0, len(text), text_w)] \
                if wrap_lines else [text]
            chunks = chunks or [""]
            out.append([(when + " ", "logtime"), (tag + " ", "logticket"),
                        (chunks[0], role)])
            for chunk in chunks[1:]:
                out.append([(" " * lead, "panel"), (chunk, role)])
        return out

    def draw(self, app: "App", win, project: Optional[Project], y: int, x: int,
             h: int, w: int, wrap_lines: bool = False) -> None:
        if project is None or h <= 0 or w <= 2:
            return
        rows = self.rows(self.lines(app, project), w - 1, wrap_lines)
        total = len(rows)
        last = max(0, total - h)
        top = last if self.top is None else max(0, min(self.top, last))
        if self.top is not None and top >= last:
            self.top = None                      # back at the end: follow
        for i in range(h):
            if top + i < total:
                paint_row(win, y + i, x, w - 1, rows[top + i])
        if not rows:
            theme.paint(win, y, x + 1, "Nothing logged yet."[: w - 2],
                        "paneldim")
        theme.scrollbar(win, y, x + w - 1, h, top, h, total)
        self._shown = (top, h, total)

    def handle_key(self, key, height: int) -> bool:
        top, h, total = getattr(self, "_shown", (0, height, 0))
        last = max(0, total - h)
        current = last if self.top is None else self.top
        if key in KEYS_UP:
            self.top = max(0, current - 1)
        elif key in KEYS_DOWN:
            self.top = min(last, current + 1)
        elif key == curses.KEY_PPAGE:
            self.top = max(0, current - max(1, h - 1))
        elif key == curses.KEY_NPAGE:
            self.top = min(last, current + max(1, h - 1))
        elif key == curses.KEY_HOME:
            self.top = 0
        elif key == curses.KEY_END:
            self.top = None
        else:
            return False
        if self.top is not None and self.top >= last:
            self.top = None
        return True


# ---------------------------------------------------------------------------
# The base view
# ---------------------------------------------------------------------------

class View:
    """A screen the desktop shows."""

    name = "view"

    def current_project(self, app: "App") -> Optional[Project]:
        return None

    def current_ticket(self, app: "App") -> Optional[Ticket]:
        return None

    def draw(self, app: "App", win, y: int, x: int, h: int, w: int) -> None:
        raise NotImplementedError

    def handle_key(self, app: "App", key) -> bool:
        return False

    def back(self, app: "App") -> bool:
        """Backspace inside the view (up a directory, say); whether it was
        used, or the previous screen should come back."""
        return False

    def keybar(self, app: "App") -> List[Tuple[str, str]]:
        return []

    def hint(self, app: "App") -> str:
        return ""


# ---------------------------------------------------------------------------
# The projects
# ---------------------------------------------------------------------------

#: The board's columns as the projects list shows them: (column, heading).
COUNT_COLUMNS = [(model.BACKLOG, "Back"), (model.IN_PROCESS, "Proc"),
                 (model.TESTING, "Test"), (model.REVIEW, "Revw"),
                 (model.BLOCKED, "Blkd"), (model.DONE, "Done")]


class ProjectsView(View):
    """Every project with its state and its board in numbers, above the
    running log of the one under the cursor."""

    name = "projects"

    def __init__(self) -> None:
        self.index = 0
        self.focus = "list"            # or "log"
        self.top = 0
        self.log = LogPane()
        self._list_h = 1
        self._log_h = 1

    def projects(self, app: "App") -> List[Project]:
        """The projects listed: every one with archived ones shown, else
        those not archived."""
        return [project for project in app.ws.sorted_projects()
                if app.show_archived or not project.archived]

    @staticmethod
    def archived_count(app: "App") -> int:
        return sum(1 for project in app.ws.projects.values()
                   if project.archived)

    def current_project(self, app: "App") -> Optional[Project]:
        found = self.projects(app)
        if not found:
            return None
        self.index = max(0, min(self.index, len(found) - 1))
        return found[self.index]

    def select(self, app: "App", project: Project) -> None:
        for i, candidate in enumerate(self.projects(app)):
            if candidate is project:
                self.index = i

    def draw(self, app: "App", win, y: int, x: int, h: int, w: int) -> None:
        projects = self.projects(app)
        list_h = max(5, min(len(projects) + 4, (h * 2) // 5))
        if h - list_h < 4:
            list_h = h
        current = self.current_project(app)
        footer = ""
        if current is not None:
            footer = truncate(current.path, max(10, w - 10))
        hidden = self.archived_count(app)
        title = f"Projects ({len(projects)})"
        if hidden:
            title = (f"Projects ({len(projects)}, {hidden} archived)"
                     if app.show_archived else
                     f"Projects ({len(projects)}; {hidden} archived, "
                     f"H shows)")
        window(win, y, x, list_h, w, title, self.focus == "list", footer)
        self._draw_list(app, win, projects, y + 1, x + 1, list_h - 2, w - 2)
        log_h = h - list_h
        if log_h >= 3:
            title = "Activity"
            if current is not None:
                title += f" {theme.glyph('dot')} {current.name}"
                if app.events_only:
                    title += " (events only)"
            window(win, y + list_h, x, log_h, w, title, self.focus == "log",
                   "End follows" if self.log.top is not None else "")
            self._log_h = log_h - 2
            self.log.draw(app, win, current, y + list_h + 1, x + 1,
                          log_h - 2, w - 2)

    def _draw_list(self, app: "App", win, projects: List[Project], y: int,
                   x: int, h: int, w: int) -> None:
        if h < 1:
            return
        counts_w = len(COUNT_COLUMNS) * 5
        fixed = 10 + counts_w + 9 + 8 + 10
        name_w = max(8, w - fixed - 1)
        show_last = w - 1 >= name_w + fixed
        head = (ljust(" Project", name_w) + ljust(" State", 10)
                + "".join(rjust(label, 5) for _, label in COUNT_COLUMNS)
                + rjust("Agents", 9) + rjust("Tokens", 8)
                + (rjust("Active", 10) if show_last else ""))
        theme.paint(win, y, x, head, "panelhead", w - 1)
        body = h - 1
        self._list_h = body
        if not projects:
            hidden = self.archived_count(app)
            text = (f"Every project is archived ({hidden}): H shows them."
                    if hidden else "No projects yet: F7 (or n) creates one.")
            theme.paint(win, y + 2, x + 2, text[: w - 4], "paneldim")
            return
        self.index = max(0, min(self.index, len(projects) - 1))
        self.top = max(min(self.top, self.index), self.index - body + 1, 0)
        for row in range(min(body, len(projects) - self.top)):
            i = self.top + row
            project = projects[i]
            selected = i == self.index and self.focus == "list"
            counts = project.counts()
            running = len([t for t in app.engine.tasks_for(project)
                           if not t.discard])
            label, state_role = state_label(project)
            base = "cursor" if selected else "panel"
            name = " " + project.name + (" (auto-approve)"
                                         if project.auto_approve else "") \
                + (" (archived)" if project.archived else "")
            segs: DocRow = [(ljust(name, name_w),
                             "cursorbright" if selected else
                             "paneldim" if project.archived else
                             "panelbright"),
                            (ljust(" " + label, 10),
                             base if selected else state_role)]
            for column, _ in COUNT_COLUMNS:
                n = counts.get(column, 0)
                role = base
                if not selected and n:
                    role = {model.REVIEW: "attention",
                            model.BLOCKED: "blocked",
                            model.DONE: "good"}.get(column, "panel")
                elif not selected:
                    role = "paneldim"
                segs.append((rjust(str(n) if n else "-", 5), role))
            agents = f"{running} {theme.glyph('gear')}" if running else "-"
            if app.engine.planning(project):
                agents = "plan " + agents if running else "planning"
            segs.append((rjust(agents, 9),
                         base if selected else ("busy" if running
                                                else "paneldim")))
            used = project.usage().tokens
            segs.append((rjust(tokens(used) if used else "-", 8),
                         base if selected else "paneldim"))
            if show_last:
                segs.append((rjust(ago(project.last_activity()), 10),
                             base if selected else "paneldim"))
            paint_row(win, y + 1 + row, x, w - 1, segs, base)
        theme.scrollbar(win, y + 1, x + w - 1, body, self.top, body,
                        len(projects))

    def handle_key(self, app: "App", key) -> bool:
        if key == 9:                                         # Tab
            self.focus = "log" if self.focus == "list" else "list"
            return True
        if self.focus == "log" and self.log.handle_key(key, self._log_h):
            return True
        if self.focus == "list":
            count = len(self.projects(app))
            if key in KEYS_UP and count:
                self.index = (self.index - 1) % count
                self.log.top = None
                return True
            if key in KEYS_DOWN and count:
                self.index = (self.index + 1) % count
                self.log.top = None
                return True
            if key == curses.KEY_HOME:
                self.index = 0
                return True
            if key == curses.KEY_END:
                self.index = max(0, count - 1)
                return True
            if key == curses.KEY_PPAGE:
                self.index = max(0, self.index - self._list_h)
                return True
            if key == curses.KEY_NPAGE:
                self.index = min(max(0, count - 1), self.index + self._list_h)
                return True
        if key in (10, 13, curses.KEY_ENTER):
            app.act("board")
            return True
        if key == ord("a"):
            app.act("archive")
            return True
        if key == ord("H"):
            app.act("show_archived")
            return True
        return False

    def keybar(self, app: "App") -> List[Tuple[str, str]]:
        return [("1", "Help"), ("2", "Reqs"), ("3", "Board"), ("4", "Log"),
                ("5", "Start"), ("6", "Pause"), ("7", "New"),
                ("8", "Restart"), ("9", "Plan"), ("10", "Quit")]

    def hint(self, app: "App") -> str:
        return ("Enter board  n new  r requirements  s start  p pause  "
                "x run  ! shell  R restart  P plan  a archive  H "
                + ("hide archived" if app.show_archived else "show archived")
                + "  Tab log  Esc menu")


# ---------------------------------------------------------------------------
# The board
# ---------------------------------------------------------------------------

STAGE_SHORT = {model.STAGE_DESIGN: "design",
               model.STAGE_DESIGN_REVIEW: "design review",
               model.STAGE_IMPLEMENT: "build",
               model.STAGE_TEST: "test", model.STAGE_REVIEW: "review",
               model.STAGE_PLAN: "plan", model.STAGE_LAUNCH: "start",
               model.STAGE_QUESTIONS: "ask", model.STAGE_OUTLINE: "outline",
               model.STAGE_CHAPTER: "write", model.STAGE_EDIT: "edit",
               model.STAGE_SHIPSLOG: "ship's log"}


class BoardView(View):
    """A project's kanban board: six columns of ticket cards, cancelled
    tickets at the foot of Done, and the ticket under the cursor in a strip
    along the bottom."""

    name = "board"

    def __init__(self, project: Project) -> None:
        self.project = project
        self.col = 0
        self.rows = dict.fromkeys(model.COLUMN_KEYS, 0)
        self.tops = dict.fromkeys(model.COLUMN_KEYS, 0)
        self._card_rows = 3
        self._body = 1
        # Open on the first column with something in it, not on an empty
        # Backlog while the work sits further along.
        for index, key in enumerate(model.COLUMN_KEYS):
            if self.cards(key):
                self.col = index
                break

    def current_project(self, app: "App") -> Optional[Project]:
        return self.project

    @property
    def column(self) -> str:
        return model.COLUMN_KEYS[self.col]

    def cards(self, column: str) -> List[Ticket]:
        """The cards in one lane, by ticket number; the Done lane ends with
        the cancelled."""
        cards = self.project.cards_in(column)
        if column == model.DONE:
            cards += self.project.cards_in(model.CANCELLED)
        return cards

    def current_ticket(self, app: "App") -> Optional[Ticket]:
        cards = self.cards(self.column)
        if not cards:
            return None
        self.rows[self.column] = max(0, min(self.rows[self.column],
                                            len(cards) - 1))
        return cards[self.rows[self.column]]

    def select(self, ticket_id: str) -> None:
        """Put the cursor on a ticket, wherever it now is."""
        ticket = self.project.tickets.get(ticket_id)
        if ticket is None:
            return
        lane = model.lane(ticket.column)
        self.col = model.COLUMN_KEYS.index(lane)
        for i, card in enumerate(self.cards(lane)):
            if card.id == ticket_id:
                self.rows[lane] = i

    def draw(self, app: "App", win, y: int, x: int, h: int, w: int) -> None:
        detail_h = 7 if h >= 18 else (5 if h >= 13 else 0)
        cols_h = h - detail_h
        count = len(model.COLUMNS)
        base_w = max(8, w // count)
        cursor_ticket = self.current_ticket(app)
        now = time.time()
        for i, (key, title) in enumerate(model.COLUMNS):
            cx = x + i * base_w
            cw = base_w if i < count - 1 else w - base_w * (count - 1)
            if cx >= x + w or cw < 4:
                break
            cards = self.cards(key)
            active = i == self.col
            caption = f"{title} {len(cards)}" if cards else title
            if key == model.DONE:
                gone = sum(1 for t in cards if t.column == model.CANCELLED)
                done = len(cards) - gone
                caption = title + (f" {done}" if done else "") + (
                    f" {theme.glyph('cross')}{gone}" if gone else "")
            window(win, y, cx, cols_h, cw, caption, active)
            self._draw_cards(app, win, key, cards, y + 1, cx + 1, cols_h - 2,
                             cw - 2, active, now)
        if detail_h:
            self._draw_detail(app, win, cursor_ticket, y + cols_h, x,
                              detail_h, w, now)

    def _card_marks(self, app: "App", ticket: Ticket,
                    now: float) -> Tuple[str, str]:
        task = app.engine.task_for(self.project, ticket.id)
        if task is not None and not task.discard:
            return (f"{theme.glyph('gear')}{STAGE_SHORT.get(task.stage, '')}",
                    "busy")
        if ticket.column == model.CANCELLED:
            return "cancelled", "paneldim"
        if ticket.held:
            return "held", "paused"
        if ticket.waiting:
            return "waits", "paused"
        if ticket.column in model.WORK_COLUMNS \
                and self.project.unfinished(ticket):
            return "waits", "paneldim"
        if ticket.column in model.WORK_COLUMNS:
            if trials.state(ticket) == trials.RUNNING:
                return "sea trials", "paneldim"
            if ticket.retry_after > now:
                return f"retry {duration(ticket.retry_after - now)}", "paused"
            # Every new Backlog ticket is still to be designed; say so only
            # where it is out of the ordinary.
            if ticket.is_docs:
                return "manual", "paneldim"
            if ticket.design_in_review:
                return "design review", "paneldim"
            if not ticket.design_complete and (
                    ticket.column != model.BACKLOG or ticket.design):
                return "to design", "paneldim"
        if ticket.column == model.REVIEW:
            return "review", "attention"
        if ticket.column == model.BLOCKED:
            return ("choose" if trials.state(ticket) == trials.CHOOSE
                    else "help"), "blocked"
        return "", "panel"

    def _draw_cards(self, app: "App", win, column: str, cards: List[Ticket],
                    y: int, x: int, h: int, w: int, active: bool,
                    now: float) -> None:
        if h < 1 or w < 3:
            return
        text_w = w - 1
        card_rows = 3 if text_w >= 12 else 2
        self._card_rows = card_rows
        per_screen = max(1, h // card_rows)
        if active:
            self._body = per_screen
        index = self.rows[column]
        top = self.tops[column]
        top = max(min(top, index), index - per_screen + 1, 0)
        self.tops[column] = top
        for slot in range(min(per_screen, len(cards) - top)):
            i = top + slot
            ticket = cards[i]
            selected = active and i == index
            row_y = y + slot * card_rows
            base = "cursor" if selected else "panel"
            mark, mark_role = self._card_marks(app, ticket, now)
            prio = {"high": "!", "low": theme.glyph("down")}.get(
                ticket.priority, " ")
            prio_role = {"high": "cardhigh", "low": "cardlow"}.get(
                ticket.priority, "panel")
            # Cancelled and held say so beside the id, where even a narrow
            # card has room, in place of the priority mark.
            if ticket.column == model.CANCELLED:
                prio, prio_role = theme.glyph("cross"), "paneldim"
            elif ticket.held:
                prio, prio_role = theme.glyph("pause"), "paused"
            elif ticket.waiting or (ticket.column in model.WORK_COLUMNS
                                    and self.project.unfinished(ticket)):
                prio, prio_role = theme.glyph("wait"), "paused"
            head: DocRow = [(ticket.id, "cursorbright" if selected
                             else "cardid"),
                            (prio, base if selected else prio_role)]
            room = text_w - len(ticket.id) - 1
            if mark and room > 3:
                shown = truncate(mark, room - 1)
                head.append((" " * (room - len(shown)), base))
                head.append((shown, base if selected else mark_role))
            paint_row(win, row_y, x, text_w, head, base)
            lines = wrap(ticket.title, text_w)
            # A cancelled ticket's title is drawn quiet: it is put aside.
            title_role = "paneldim" if ticket.column == model.CANCELLED \
                else "panel"
            for extra in range(1, card_rows):
                text = lines[extra - 1] if extra - 1 < len(lines) else ""
                if extra == card_rows - 1 and len(lines) > card_rows - 1:
                    text = truncate(text + " " * text_w, text_w - 1) + "~"
                paint_row(win, row_y + extra, x, text_w,
                          [(text, base if selected else title_role)], base)
        if not cards and active and h >= 2:
            hint = "n: new ticket" if column == model.BACKLOG else "empty"
            theme.paint(win, y + 1, x + 1, truncate(hint, w - 2), "paneldim")
        theme.scrollbar(win, y, x + w - 1, h, top, per_screen, len(cards))

    def _status_line(self, app: "App", ticket: Ticket,
                     now: float) -> Tuple[str, str]:
        task = app.engine.task_for(self.project, ticket.id)
        if trials.state(ticket) == trials.RUNNING and not ticket.held \
                and ticket.column in model.WORK_COLUMNS:
            text = "Sea trials: " + "; ".join(
                f"{trials.side(e)} {trials.standing(e)}"
                for e in trials.sides(self.project, ticket)) + "."
            if self.project.state != model.RUNNING:
                return f"{text} Paused (s starts the project).", "paused"
            return text, "busy" if task is not None else "panel"
        if task is not None and not task.discard:
            return (f"{model.STAGE_VERBS[task.stage].capitalize()} for "
                    f"{duration(now - task.started)} with {task.agent} "
                    f"({task.what()}).", "busy")
        if ticket.column == model.CANCELLED:
            return ("Cancelled: never worked on, nothing merged. m moves it "
                    "back.", "paneldim")
        if ticket.held:
            return ("Held by you: no run starts on it until h releases it.",
                    "paused")
        waits = self.project.unfinished(ticket)
        if ticket.waiting:
            back = model.column_title(ticket.wait_from or model.BACKLOG)
            return (f"Waiting for {waiting_for(self.project, waits)} to be "
                    f"Done; then back to {back} by itself.", "paused")
        if waits and ticket.column in model.WORK_COLUMNS:
            return (f"Waits for {waiting_for(self.project, waits)} to be "
                    f"Done before it can start.", "paused")
        if ticket.column == model.REVIEW:
            if self.project.auto_approve:
                if self.project.state != model.RUNNING:
                    return ("Auto-approve: merged and put in Done once the "
                            "project runs (s starts it).", "paused")
                return ("Auto-approve: being merged and put in Done.",
                        "panel")
            return ("Waiting for you to review it: d marks it done, c "
                    "comments, m moves it back.", "attention")
        if trials.state(ticket) == trials.CHOOSE:
            return (f"{trials.summary(self.project, ticket)} (Ticket > Sea "
                    f"trials)", "blocked")
        if ticket.column == model.BLOCKED:
            last = next((c for c in reversed(ticket.comments)
                         if c.get("author") != model.AUTHOR_HUMAN), None)
            why = str(last.get("text", "")).strip().split("\n")[0] \
                if last else ""
            if why.lower().startswith("blocked:"):
                why = why[len("blocked:"):].strip()
            return (f"Blocked: {why or 'needs a person'} (c comments, m "
                    f"moves it back)", "blocked")
        if ticket.column == model.DONE:
            return "Done.", "good"
        if ticket.retry_after > now:
            tokens = app.engine.agent_for(
                self.project, app.engine.stage_for(ticket)) \
                in app.engine.tokens_waiting(now)
            return (f"Retrying in {duration(ticket.retry_after - now)} "
                    + ("when its agent's tokens are back"
                       if tokens else "after a failure")
                    + " (y retries now).", "paused")
        if self.project.state != model.RUNNING:
            return "Waiting: the project is paused (s starts it).", "paused"
        stage = model.STAGE_VERBS[app.engine.stage_for(ticket)]
        return f"Next: {stage}, when an agent is free.", "panel"

    def _draw_detail(self, app: "App", win, ticket: Optional[Ticket], y: int,
                     x: int, h: int, w: int, now: float) -> None:
        title = ticket.id if ticket is not None else "No ticket"
        window(win, y, x, h, w, title, False)
        inner = w - 4
        if ticket is None:
            theme.paint(win, y + 1, x + 2,
                        truncate("n creates a ticket; P plans tickets from "
                                 "the requirements.", inner), "paneldim")
            return
        rows: List[DocRow] = [[(ticket.title, "heading")]]
        if ticket.is_docs:
            design = ("manual ticket: no design needed", "good")
        elif ticket.design_complete:
            design = (f"design complete {theme.glyph('check')}", "good")
        elif ticket.design_in_review:
            design = ("design written; its review is next", "label")
        elif ticket.design:
            design = (f"design: {plural(len(ticket.design_problems), 'gap')}",
                      "bad")
        else:
            design = ("design not written yet", "paneldim")
        rows.append([(model.column_title(ticket.column), "panelbright"),
                     (f"  {theme.glyph('dot')}  {ticket.priority} priority  "
                      f"{theme.glyph('dot')}  ", "label"), design,
                     (f"  {theme.glyph('dot')}  attempts {ticket.attempts}/"
                      f"{app.settings.max_attempts}", "label"),
                     (f"  {theme.glyph('dot')}  "
                      f"{usage_text(app.settings, ticket, self.project)}", "label")])
        rows.append([self._status_line(app, ticket, now)])
        if ticket.comments and h >= 7:
            last = ticket.comments[-1]
            who = {model.AUTHOR_HUMAN: "You", model.AUTHOR_AGENT: "Agent",
                   model.AUTHOR_SYSTEM: "yardarm"}.get(str(last.get("author")),
                                                         "?")
            first = str(last.get("text", "")).strip().split("\n")[0]
            rows.append([(f"{who}, {short_time(last.get('time'))}: ",
                          "subheading"), (first, "text")])
        for i, row in enumerate(rows[: h - 2]):
            paint_row(win, y + 1 + i, x + 2, inner, row)

    def handle_key(self, app: "App", key) -> bool:
        count = len(model.COLUMNS)
        if key == curses.KEY_LEFT:
            self.col = (self.col - 1) % count
            return True
        if key == curses.KEY_RIGHT or key == 9:
            self.col = (self.col + 1) % count
            return True
        if key == curses.KEY_BTAB:
            self.col = (self.col - 1) % count
            return True
        cards = self.cards(self.column)
        if key in KEYS_UP and cards:
            self.rows[self.column] = (self.rows[self.column] - 1) % len(cards)
            return True
        if key in KEYS_DOWN and cards:
            self.rows[self.column] = (self.rows[self.column] + 1) % len(cards)
            return True
        if key == curses.KEY_HOME:
            self.rows[self.column] = 0
            return True
        if key == curses.KEY_END:
            self.rows[self.column] = max(0, len(cards) - 1)
            return True
        if key == curses.KEY_PPAGE:
            self.rows[self.column] = max(0, self.rows[self.column]
                                         - self._body)
            return True
        if key == curses.KEY_NPAGE:
            self.rows[self.column] = min(max(0, len(cards) - 1),
                                         self.rows[self.column] + self._body)
            return True
        if key in (10, 13, curses.KEY_ENTER):
            app.act("open_ticket")
            return True
        return False

    def keybar(self, app: "App") -> List[Tuple[str, str]]:
        return [("1", "Help"), ("2", "Reqs"), ("3", "Open"), ("4", "Edit"),
                ("5", "Start"), ("6", "Pause"), ("7", "New"), ("8", "Move"),
                ("9", "Done"), ("10", "Quit")]

    def hint(self, app: "App") -> str:
        keys = ("n new  c comment  a note  m move  < > shift  d done  "
                "Enter open  x run  ! shell  h hold  X cancel  Bksp back  "
                "Esc menu")
        if self.project.auto_approve:
            return "Auto-approve on  " + keys
        return keys


# ---------------------------------------------------------------------------
# One ticket
# ---------------------------------------------------------------------------

AUTHOR_NAMES = {model.AUTHOR_HUMAN: "You", model.AUTHOR_AGENT: "Agent",
                model.AUTHOR_SYSTEM: "yardarm",
                # Comments written when yardarm was called dropbuild.
                "dropbuild": "yardarm"}


class Document:
    """Rows of styled text, wrapped to a width, built a section at a time."""

    def __init__(self, width: int) -> None:
        self.width = max(10, width)
        self.rows: List[DocRow] = []

    def blank(self) -> None:
        if self.rows and self.rows[-1]:
            self.rows.append([])

    def heading(self, text: str, role: str = "heading") -> None:
        self.blank()
        self.rows.append([(text, role)])
        self.rows.append([(theme.glyph("h1") * min(self.width, len(text) + 2),
                           role)])

    def line(self, *segs: Seg) -> None:
        self.rows.append(list(segs))

    def para(self, text: str, role: str = "text", indent: int = 0,
             first: Optional[List[Seg]] = None) -> None:
        lead = list(first or [])
        lead_w = sum(len(t) for t, _ in lead)
        width = self.width - indent - lead_w
        for i, line in enumerate(wrap(text, max(10, width)) or [""]):
            if i == 0:
                self.rows.append([(" " * indent, "panel")] + lead
                                 + [(line, role)])
            else:
                self.rows.append([(" " * (indent + lead_w), "panel"),
                                  (line, role)])

    def bullets(self, items: List[str], role: str = "text",
                indent: int = 2) -> None:
        for item in items:
            self.para(item, role, indent,
                      first=[(theme.glyph("bullet") + " ", role)])


def usage_text(settings, ticket: Ticket, project: Project) -> str:
    """A ticket's tokens for a line: "1.2M tokens, $3.10", with its cap."""
    used = project.ticket_usage(ticket)
    text = f"{tokens(used.tokens)} tokens"
    cap = settings.ticket_tokens
    if cap:
        text += f" ({tokens(max(0, used.tokens - ticket.budget_from))} of " \
                f"{tokens(cap)} cap)"
    price = settings.price(used)
    if price:
        text += f", ${price:.2f}"
    return text


def waiting_for(project: Project, ids: List[str]) -> str:
    """Tickets named with where each is: "TA-001 (In Process)"."""
    return ", ".join(
        f"{i} ({model.column_title(project.tickets[i].column)})"
        if i in project.tickets else i for i in ids)


def _findings(doc: Document, title: str,
              findings: List[Dict[str, Any]]) -> None:
    """A review's findings on the ticket page: the design review's, whose
    "file" is the design field, or the code review's."""
    blocking = sum(1 for f in findings if f.get("blocking"))
    doc.heading(f"{title} ({plural(len(findings), 'finding')}"
                + (f", {blocking} blocking" if blocking else
                   ", none blocking") + ")")
    for finding in findings:
        where = str(finding.get("file") or "")
        if where and finding.get("line"):
            where += f":{finding['line']}"
        doc.para(str(finding.get("problem", "")), "text", 4,
                 first=[("  " + ("blocking " if finding.get("blocking")
                                 else "note     "),
                         "bad" if finding.get("blocking") else "label"),
                        (f"{where}  " if where else "", "panelbright")])
        if finding.get("focus"):
            doc.para(f"({finding['focus']})", "textdim", 4)


def ticket_document(app: "App", project: Project, ticket: Ticket,
                    width: int) -> List[DocRow]:
    """Everything about a ticket, laid out to read top to bottom."""
    doc = Document(width)
    now = time.time()
    doc.line((f"{ticket.id}  ", "cardid"), (ticket.title, "heading"))
    doc.line(("Column ", "label"),
             (model.column_title(ticket.column), "panelbright"),
             ("   Priority ", "label"), (ticket.priority, "panelbright"),
             ("   Attempts ", "label"),
             (f"{ticket.attempts}/{app.settings.max_attempts}", "panelbright"))
    doc.line(("Created ", "label"), (stamp(ticket.created), "textdim"),
             ("   Updated ", "label"), (stamp(ticket.updated), "textdim"))
    complexity = model.complexity_of(ticket)
    if complexity:
        doc.line(("Complexity ", "label"), (complexity, "panelbright"),
                 ("   set by you" if ticket.complexity_owner else
                  "   as the designer rated it", "textdim"))
    if ticket.depends_on:
        parts: DocRow = [("Depends on ", "label")]
        for n, other_id in enumerate(ticket.depends_on):
            other = project.tickets.get(other_id)
            where = model.column_title(other.column) if other else "gone"
            finished = other is None or other.column in \
                model.FINISHED_COLUMNS
            parts.append((("" if n == 0 else ",  ") + other_id, "panelbright"))
            parts.append((f" {where}"
                          + (f" {theme.glyph('check')}" if finished else ""),
                          "good" if finished else "textdim"))
        parts.append(("   e changes it", "label"))
        doc.line(*parts)
    task = app.engine.task_for(project, ticket.id)
    if task is not None and not task.discard:
        doc.line(("Now ", "label"),
                 (f"{model.STAGE_VERBS[task.stage]} for "
                  f"{duration(now - task.started)} with {task.agent} "
                  f"({task.what()}) -- o shows its output", "busy"))
    elif ticket.waiting:
        doc.line(("Now ", "label"),
                 (f"waiting in Blocked for "
                  f"{waiting_for(project, project.unfinished(ticket))}; it "
                  f"goes back to "
                  f"{model.column_title(ticket.wait_from or model.BACKLOG)}"
                  f" by itself once they are Done", "paused"))
    elif ticket.column == model.CANCELLED:
        doc.line(("Now ", "label"),
                 ("cancelled: never worked on, nothing of it merged -- m "
                  "moves it back", "paneldim"))
    elif ticket.held:
        doc.line(("Now ", "label"),
                 ("held by you: no run starts on it, and the project's other "
                  "tickets carry on -- h releases it", "paused"))
    elif ticket.retry_after > now:
        doc.line(("Now ", "label"),
                 (f"waiting {duration(ticket.retry_after - now)} before "
                  f"trying again", "paused"))
    elif ticket.review_pending and ticket.column == model.TESTING:
        doc.line(("Now ", "label"),
                 ("passed testing; the code review is next", "busy"))

    entrants = trials.sides(project, ticket)
    if entrants:
        doc.heading("Sea trials")
        doc.para(trials.summary(project, ticket), "text", 2)
        for entrant in entrants:
            chosen = ticket.trial.get("winner") == entrant.id
            doc.para(trials.result_line(entrant), "text", 2, first=[
                (f"{theme.glyph('check' if chosen else 'dot')} ",
                 "good" if chosen else "label")])
        doc.para("Ticket > Sea trials shows what each of them changed"
                 + (" and takes one for the ticket's work."
                    if trials.choosable(project, ticket) else "."),
                 "textdim", 2)

    doc.heading("Description")
    doc.para(ticket.description or "(none)",
             "text" if ticket.description else "textdim")

    if ticket.is_docs:
        doc.heading("Manual")
        doc.para("A docs ticket: it changes the project's manual, in "
                 "manual/, and skips the design stage. The manual's check "
                 "must pass before it goes to Review; Manual > Build shows "
                 "the book.", "textdim")
    else:
        status = ("complete" if ticket.design_complete else
                  "written; its review is next" if ticket.design_in_review
                  else f"{plural(len(ticket.design_problems), 'gap')}"
                  if ticket.design else "not written yet")
        doc.heading(f"Design document ({status})")
        if not ticket.design:
            doc.para("The design stage writes this before the ticket is built: "
                     "every field below, in detail. f edits a field yourself.",
                     "textdim")
        for spec in model.DESIGN_FIELDS:
            value = ticket.design.get(spec.key)
            problems = model.field_problems(spec, value)
            mark = theme.glyph("cross") if problems else theme.glyph("check")
            doc.blank()
            doc.line((f"{mark} ", "bad" if problems else "good"),
                     (spec.title, "subheading"))
            if spec.kind == "list":
                items = model.as_items(value)
                if items:
                    doc.bullets(items)
                else:
                    doc.para("(empty)", "textdim", 2)
            else:
                text = model.as_text(value)
                doc.para(text or "(empty)", "text" if text else "textdim", 2)
            for problem in problems:
                doc.para(problem, "bad", 2)

    doc.heading(f"Notes ({len(ticket.notes)})")
    if not ticket.notes:
        doc.para("Notes are instructions the agent reads every time it works "
                 "on this ticket. a adds one.", "textdim")
    for note in ticket.notes:
        doc.para(str(note.get("text", "")), "text", 2,
                 first=[(f"{stamp(note.get('time'))}  ", "logtime")])

    doc.heading(f"Comments ({len(ticket.comments)})")
    if not ticket.comments:
        doc.para("No comments yet. c adds one.", "textdim")
    for entry in ticket.comments:
        who = AUTHOR_NAMES.get(str(entry.get("author")),
                               str(entry.get("author", "?")))
        stage = entry.get("stage")
        doc.blank()
        doc.line((f"{who}", "subheading"),
                 (f" ({stage})" if stage else "", "label"),
                 (f"  {stamp(entry.get('time'))}", "logtime"))
        doc.para(str(entry.get("text", "")), "text", 2)

    doc.heading("History")
    for event in ticket.history:
        before = model.column_title(event.get("from", "")) \
            if event.get("from") else "new"
        after = model.column_title(event.get("to", ""))
        why = f" ({event['why']})" if event.get("why") else ""
        doc.para(f"{before} {theme.glyph('arrow')} {after}  by "
                 f"{event.get('actor', '?')}{why}", "text", 2,
                 first=[(f"{stamp(event.get('time'))}  ", "logtime")])

    for title, findings in (("Design review", ticket.design_findings),
                            ("Code review", ticket.findings)):
        if findings:
            _findings(doc, title, findings)

    if ticket.whole_manual:
        chapters = model.outline_chapters(ticket.outline)
        done = set(ticket.chapters_done)
        one = manualsizes.small(manualsizes.of(ticket.outline))
        doc.heading("Outline" if one or not chapters else
                    f"Outline ({len(done & {c['file'] for c in chapters})} "
                    f"of {plural(len(chapters), 'chapter')} written)")
        if not chapters:
            doc.para("Not outlined yet: the first step chooses how big the "
                     "manual should be and its form, and plans it.",
                     "textdim")
        elif ticket.outline.get("size"):
            doc.para(f"A {manualsizes.of(ticket.outline).name}"
                     + (f": {ticket.outline['form']}"
                        if ticket.outline.get("form") else ""), "text", 2)
        if ticket.outline.get("story"):
            doc.para(f"Worked story: {ticket.outline['story']}", "text", 2)
        for part in ticket.outline.get("parts") or []:
            if part.get("title"):
                doc.para(str(part["title"]), "subheading", 2)
            for chapter in part.get("chapters") or []:
                mark = theme.glyph("check") if chapter["file"] in done \
                    else theme.glyph("dot")
                doc.para(f"{chapter.get('title', '')}  ({chapter['file']})",
                         "text", 6,
                         first=[(f"    {mark} ", "good" if chapter["file"]
                                 in done else "label")])

    if not ticket.is_docs:
        doc.heading(f"Checks ({len(ticket.checks)})")
        if not ticket.checks:
            doc.para(
                (f"No checks were run yet. yardarm runs {project.checks} "
                 f"itself once the tester passes the ticket.")
                if project.checks else
                ("No checks were run: the project has no check command. "
                 "Project > Check command sets one, or an agent gives one "
                 "on a YARDARM-CHECK: line."), "textdim")
        for check in reversed(ticket.checks):
            passed = check.get("outcome") == "passed"
            code = check.get("exit")
            ended = (f"exit {code}" if code is not None else "stopped") \
                if check.get("kind") != "start" else str(check.get("how", ""))
            doc.para(("Started it: " if check.get("kind") == "start" else "")
                     + f"{check.get('command', '?')}  {ended}"
                     f"  {duration(float(check.get('seconds') or 0))}"
                     f"  after {check.get('after', 'testing')}"
                     + (f" ({check['runs']})" if check.get("runs") else ""),
                     "good" if passed else "bad", 2,
                     first=[(f"{stamp(check.get('time'))}  ", "logtime")])

    doc.heading(f"Runs ({len(ticket.runs)}; "
                f"{usage_text(app.settings, ticket, project)})")
    if not ticket.runs:
        doc.para("No agent has worked on this ticket yet.", "textdim")
    for run in reversed(ticket.runs):
        started = run.get("started") or 0
        ended_at = run.get("ended")
        took = duration((ended_at or now) - started) if started else "?"
        outcome = run.get("outcome", "?")
        role = {"running": "busy", "done": "good", "passed": "good",
                "complete": "good"}.get(outcome, "textdim")
        if outcome in ("failed", "failed tests", "changed the program",
                       "blocked", "short",
                       "could not start"):
            role = "bad"
        used = Usage.from_dict(run.get("usage"))
        doc.line((f"  #{run.get('n', '?'):<3}", "cardid"),
                 (f"{run_stage(run):<10}", "panelbright"),
                 (f"{run.get('agent', ''):<8}", "label"),
                 (f"{stamp(started)}  {took:>7}  ", "textdim"),
                 (f"{tokens(used.tokens) if used.reported else '-':>6} tok  ",
                  "textdim"),
                 (outcome, role),
                 (f"  {run['model']}" if run.get("model") else "", "textdim"))
    return doc.rows


class TicketView(View):
    """One ticket in full, as a document that scrolls."""

    name = "ticket"

    def __init__(self, project: Project, ticket_id: str) -> None:
        self.project = project
        self.ticket_id = ticket_id
        self.top = 0
        self._body = 1
        self._total = 0

    def current_project(self, app: "App") -> Optional[Project]:
        return self.project

    def current_ticket(self, app: "App") -> Optional[Ticket]:
        return self.project.tickets.get(self.ticket_id)

    def draw(self, app: "App", win, y: int, x: int, h: int, w: int) -> None:
        ticket = self.current_ticket(app)
        title = f"{self.ticket_id} {theme.glyph('dot')} {self.project.name}"
        window(win, y, x, h, w, title, True,
               f"{model.column_title(ticket.column)}" if ticket else "")
        if ticket is None:
            theme.paint(win, y + 2, x + 3, "This ticket no longer exists.",
                        "bad")
            return
        body = h - 2
        rows = ticket_document(app, self.project, ticket, w - 6)
        self._body = body
        self._total = len(rows)
        self.top = max(0, min(self.top, len(rows) - body))
        for i in range(min(body, len(rows) - self.top)):
            paint_row(win, y + 1 + i, x + 2, w - 5, rows[self.top + i])
        theme.scrollbar(win, y + 1, x + w - 1, body, self.top, body,
                        len(rows))

    def handle_key(self, app: "App", key) -> bool:
        last = max(0, self._total - self._body)
        if key in KEYS_UP:
            self.top = max(0, self.top - 1)
        elif key in KEYS_DOWN:
            self.top = min(last, self.top + 1)
        elif key in (curses.KEY_PPAGE,):
            self.top = max(0, self.top - max(1, self._body - 1))
        elif key in (curses.KEY_NPAGE, ord(" ")):
            self.top = min(last, self.top + max(1, self._body - 1))
        elif key in (curses.KEY_HOME, ord("g")):
            self.top = 0
        elif key in (curses.KEY_END, ord("G")):
            # The bottom (DB-034): End, or G on a keyboard without an End
            # key, such as a Mac laptop's.
            self.top = last
        else:
            return False
        return True

    def keybar(self, app: "App") -> List[Tuple[str, str]]:
        return [("1", "Help"), ("2", "Reqs"), ("3", "Output"), ("4", "Edit"),
                ("5", "Field"), ("6", "Note"), ("7", "Comment"),
                ("8", "Move"), ("9", "Done"), ("10", "Quit")]

    def hint(self, app: "App") -> str:
        return ("G bottom  g top  e edit  f field  a note  c comment  m move  "
                "d done  D redesign  o output  h hold  X cancel  Bksp back")


# ---------------------------------------------------------------------------
# Logs
# ---------------------------------------------------------------------------

class LogView(View):
    """A project's running log -- all of it, or one ticket's -- full size."""

    name = "log"

    def __init__(self, project: Project, ticket: str = "") -> None:
        self.project = project
        self.pane = LogPane(ticket)
        self._body = 1

    def current_project(self, app: "App") -> Optional[Project]:
        return self.project

    def current_ticket(self, app: "App") -> Optional[Ticket]:
        return self.project.tickets.get(self.pane.ticket) \
            if self.pane.ticket else None

    def draw(self, app: "App", win, y: int, x: int, h: int, w: int) -> None:
        title = f"Activity {theme.glyph('dot')} {self.project.name}"
        if self.pane.ticket:
            title += f" {theme.glyph('dot')} {self.pane.ticket}"
        if app.events_only:
            title += " (events only)"
        window(win, y, x, h, w, title, True,
               "End follows" if self.pane.top is not None else "following")
        self._body = h - 2
        self.pane.draw(app, win, self.project, y + 1, x + 1, h - 2, w - 2,
                       wrap_lines=True)

    def handle_key(self, app: "App", key) -> bool:
        return self.pane.handle_key(key, self._body)

    def keybar(self, app: "App") -> List[Tuple[str, str]]:
        return [("1", "Help"), ("2", "Reqs"), ("3", "Board"), ("4", "Events"),
                ("5", "Start"), ("6", "Pause"), ("7", ""), ("8", "Restart"),
                ("9", "Plan"), ("10", "Quit")]

    def hint(self, app: "App") -> str:
        return "v events only / everything  End follow  Bksp back  Esc menu"


def scorecard_document(card: List[scorecard.Row],
                       offers: List[scorecard.Suggestion],
                       width: int) -> List[DocRow]:
    """The scorecard as rows: a table for each stage, then what it
    suggests."""
    doc = Document(width)
    if not card:
        doc.para("Nothing to show yet: no agent has finished a run on a code "
                 "ticket here.", "paneldim")
        return doc.rows
    name_w = max(12, doc.width - 53)
    for stage, title in scorecard.STAGES:
        found = [row for row in card if row.stage == stage]
        if not found:
            continue
        judged = stage in scorecard.JUDGED
        doc.heading(title)
        doc.line((ljust("Agent and model", name_w) + ljust(" Tickets are", 13)
                  + rjust("Runs", 5) + rjust("Tickets", 8)
                  + rjust("First pass" if judged else "", 15)
                  + rjust("Tokens each", 12), "paneldim"))
        for row in found:
            name = f"{row.agent} {row.model or '(its default)'}"
            segs: DocRow = [
                (ljust(truncate(name, name_w), name_w), "panelbright"),
                (ljust(" " + (row.complexity or "not rated"), 13)
                 + rjust(str(row.runs), 5) + rjust(str(row.tickets), 8),
                 "text")]
            if not judged:
                segs.append((rjust("", 15), "text"))
            elif not row.judged:
                segs.append((rjust("-", 15), "paneldim"))
            else:
                few = row.judged < scorecard.ENOUGH
                share = "few" if few else \
                    f"{100 * row.passed // row.judged}%"
                segs.append((rjust(f"{row.passed} of {row.judged} {share}",
                                   15), "paneldim" if few else "text"))
            each = row.per_ticket
            segs.append((rjust("not told" if each is None else tokens(each),
                               12), "paneldim" if each is None else "text"))
            doc.line(*segs)
    doc.heading("Suggestions")
    for offer in offers:
        doc.bullets([suggestion_text(offer)])
    if offers:
        doc.para("Enter sets one, after asking.", "paneldim", 2)
    else:
        doc.para(f"None: no model an agent has used is clearly ahead of the "
                 f"one it uses now. Both need {scorecard.ENOUGH} tickets "
                 f"counted.", "paneldim", 2)
    doc.heading("How to read this")
    doc.para("First pass: tickets whose first build went on to Review with "
             "nothing sending it back, or whose first design cleared its "
             "bars and its review. \"few\" marks too few tickets to go by. "
             "Tokens each: a ticket's tokens at that stage, every try "
             "included. Tickets were not shared out at random, so a model "
             "given the harder ones looks worse than it is.", "paneldim")
    return doc.rows


def suggestion_text(offer: scorecard.Suggestion) -> str:
    """What a suggestion says: the setting, and the counts behind it."""
    what = "designs" if offer.stage == model.STAGE_DESIGN else \
        f"builds of {offer.role} tickets"
    return (f"{offer.agent}: {offer.model} for {offer.role} "
            f"{'tickets' if offer.role != offer.stage else 'runs'}. "
            f"{offer.passed} of {offer.judged} first {what} passed, against "
            f"{offer.current_passed} of {offer.current_judged} with "
            f"{offer.current or 'its default model'}, in use now.")


def rule_text(rule: Dict[str, Any]) -> str:
    """A proposed rule with its evidence, for the dialog that asks."""
    of = [str(t) for t in rule.get("tickets") or []]
    shown = ", ".join(of[:8]) + (f" and {len(of) - 8} more"
                                 if len(of) > 8 else "")
    spent = rule.get("tokens")
    cost = (f"The rework took about {tokens(spent)} tokens."
            if isinstance(spent, int) else
            "What the rework took was not reported.")
    why = f"{rule['why']}\n" if rule.get("why") else ""
    return (f"{rule['rule']}\n\n{why}Seen in {len(of)} of "
            f"{rule.get('built', len(of))} tickets built: {shown}. {cost}")


class ScorecardView(View):
    """How each model has done, for one project or all of them (DB-059)."""

    name = "scorecard"
    #: Seconds between counts: the screen is redrawn far more often.
    EVERY = 2.0

    def __init__(self, project: Optional[Project], everything: bool) -> None:
        self.project = project
        self.everything = everything or project is None
        self.top = 0
        self._body = 1
        self._total = 0
        self._counted = 0.0
        self.card: List[scorecard.Row] = []
        self.offers: List[scorecard.Suggestion] = []

    def current_project(self, app: "App") -> Optional[Project]:
        return self.project

    def count(self, app: "App", fresh: bool = False) -> None:
        """Count again, if it is time to or ``fresh`` is asked for."""
        at = time.monotonic()
        if self._counted and not fresh and at - self._counted < self.EVERY:
            return
        with app.ws.lock:
            chosen = list(app.ws.projects.values()) \
                if self.everything or self.project is None else [self.project]
            self.card = scorecard.rows(
                [t for project in chosen
                 for t in [*project.tickets.values(),
                           *project.entrants.values()]])
            self.offers = scorecard.suggestions(self.card,
                                                app.settings.profiles)
        self._counted = at

    def draw(self, app: "App", win, y: int, x: int, h: int, w: int) -> None:
        self.count(app)
        where = "every project" if self.everything or self.project is None \
            else self.project.name
        window(win, y, x, h, w, f"Scorecard {theme.glyph('dot')} {where}",
               True)
        rows = scorecard_document(self.card, self.offers, w - 6)
        self._body = h - 2
        self._total = len(rows)
        self.top = max(0, min(self.top, len(rows) - self._body))
        for i in range(min(self._body, len(rows) - self.top)):
            paint_row(win, y + 1 + i, x + 2, w - 5, rows[self.top + i])
        theme.scrollbar(win, y + 1, x + w - 1, self._body, self.top,
                        self._body, len(rows))

    def handle_key(self, app: "App", key) -> bool:
        if key == ord("a"):
            if self.project is not None:
                self.everything = not self.everything
                self.top = 0
                self.count(app, fresh=True)
            return True
        if key in (curses.KEY_ENTER, 10, 13):
            app.act("scorecard_use")
            return True
        top = _scroll(key, self.top, self._body, self._total)
        if top is None:
            return False
        self.top = top
        return True

    def keybar(self, app: "App") -> List[Tuple[str, str]]:
        return [("1", "Help"), ("10", "Quit")]

    def hint(self, app: "App") -> str:
        scope = "" if self.project is None else \
            f"a {self.project.name} only  " if self.everything else \
            "a every project  "
        use = "Enter use a suggestion  " if self.offers else ""
        return f"{scope}{use}Bksp back  Esc menu"


class RunLogView(View):
    """The full output of one agent run, read from its log file, following
    it while the run goes on."""

    name = "runlog"
    MAX_BYTES = 2 * 1024 * 1024

    def __init__(self, project: Project, ticket_id: str, path: str,
                 title: str) -> None:
        self.project = project
        self.ticket_id = ticket_id
        self.path = path
        self.title = title
        self.top: Optional[int] = None
        self._lines: List[str] = []
        self._size = -1
        self._body = 1
        self._total = 0

    def current_project(self, app: "App") -> Optional[Project]:
        return self.project

    def current_ticket(self, app: "App") -> Optional[Ticket]:
        return self.project.tickets.get(self.ticket_id)

    def _read(self) -> None:
        try:
            size = os.path.getsize(self.path)
        except OSError:
            self._lines = ["(no output yet)"]
            return
        if size == self._size:
            return
        self._size = size
        try:
            with open(self.path, "rb") as handle:
                handle.seek(max(0, size - self.MAX_BYTES))
                text = handle.read().decode("utf-8", "replace")
        except OSError as exc:
            self._lines = [f"(could not read: {exc})"]
            return
        self._lines = text.split("\n")

    def draw(self, app: "App", win, y: int, x: int, h: int, w: int) -> None:
        self._read()
        window(win, y, x, h, w, self.title, True,
               "End follows" if self.top is not None else "following")
        width = max(1, w - 3)
        rows: List[DocRow] = []
        for line in self._lines:
            role = "logtime" if line.startswith("# ") else "logagent"
            for i in range(0, max(1, len(line)), width):
                rows.append([(line[i:i + width], role)])
        body = h - 2
        self._body = body
        self._total = len(rows)
        last = max(0, len(rows) - body)
        top = last if self.top is None else max(0, min(self.top, last))
        for i in range(min(body, len(rows) - top)):
            paint_row(win, y + 1 + i, x + 1, width, rows[top + i])
        theme.scrollbar(win, y + 1, x + w - 1, body, top, body, len(rows))

    def handle_key(self, app: "App", key) -> bool:
        last = max(0, self._total - self._body)
        current = last if self.top is None else self.top
        if key in KEYS_UP:
            self.top = max(0, current - 1)
        elif key in KEYS_DOWN:
            self.top = min(last, current + 1)
        elif key == curses.KEY_PPAGE:
            self.top = max(0, current - max(1, self._body - 1))
        elif key == curses.KEY_NPAGE:
            self.top = min(last, current + max(1, self._body - 1))
        elif key == curses.KEY_HOME:
            self.top = 0
        elif key == curses.KEY_END:
            self.top = None
        else:
            return False
        if self.top is not None and self.top >= last:
            self.top = None
        return True

    def keybar(self, app: "App") -> List[Tuple[str, str]]:
        return [("1", "Help"), ("2", ""), ("3", ""), ("4", ""), ("5", ""),
                ("6", ""), ("7", ""), ("8", ""), ("9", ""), ("10", "Quit")]

    def hint(self, app: "App") -> str:
        return "Up/Down PgUp/PgDn scroll  End follow  i ask it  Bksp back"


# ---------------------------------------------------------------------------
# Files
# ---------------------------------------------------------------------------

def _scroll(key, top: int, body: int, total: int) -> Optional[int]:
    """Where ``top`` goes for a scrolling key, or None for another key."""
    last = max(0, total - body)
    if key in KEYS_UP:
        return max(0, top - 1)
    if key in KEYS_DOWN:
        return min(last, top + 1)
    if key == curses.KEY_PPAGE:
        return max(0, top - max(1, body - 1))
    if key in (curses.KEY_NPAGE, ord(" ")):
        return min(last, top + max(1, body - 1))
    if key == curses.KEY_HOME:
        return 0
    if key == curses.KEY_END:
        return last
    return None


class FilesView(View):
    """A project's directory and everything under it, a directory at a time,
    in the manner of a commander's panel.  It never goes above the project.
    """

    name = "files"
    UP = ".."

    def __init__(self, project: Project, directory: str = "") -> None:
        self.project = project
        self.root = project.path
        self.directory = directory if directory and files.within(
            self.root, directory) else self.root
        self.index = 0
        self.top = 0
        self._body = 1
        self._entries: List[files.Entry] = []
        self._stamp: Tuple[str, float] = ("", -1.0)
        self.error = ""

    def current_project(self, app: "App") -> Optional[Project]:
        return self.project

    # -- the listing ---------------------------------------------------------
    def entries(self) -> List[files.Entry]:
        """The directory's entries, ".." first unless at the project's top;
        read again whenever the directory changes on disk."""
        try:
            mtime = os.stat(self.directory).st_mtime
        except OSError:
            mtime = -2.0
        if self._stamp != (self.directory, mtime):
            self._stamp = (self.directory, mtime)
            try:
                listed = files.list_dir(self.directory)
                self.error = ""
            except OSError as exc:
                listed = []
                self.error = exc.strerror or str(exc)
            if os.path.abspath(self.directory) != os.path.abspath(self.root):
                listed.insert(0, files.Entry(
                    self.UP, os.path.dirname(self.directory), True, 0, 0.0,
                    False))
            self._entries = listed
        return self._entries

    def selected(self) -> Optional[files.Entry]:
        found = self.entries()
        if not found:
            return None
        self.index = max(0, min(self.index, len(found) - 1))
        return found[self.index]

    def selected_file(self) -> Optional[str]:
        entry = self.selected()
        return entry.path if entry is not None and not entry.is_dir else None

    def relative(self, path: str) -> str:
        rel = os.path.relpath(path, os.path.dirname(self.root))
        return rel if rel != "." else self.project.slug

    # -- moving about --------------------------------------------------------
    def enter(self, path: str, select: str = "") -> None:
        if not files.within(self.root, path):
            path = self.root
        self.directory = path
        self._stamp = ("", -1.0)
        self.index = 0
        self.top = 0
        if select:
            for i, entry in enumerate(self.entries()):
                if entry.name == select:
                    self.index = i
                    break

    def up(self) -> bool:
        if os.path.abspath(self.directory) == os.path.abspath(self.root):
            return False
        self.enter(os.path.dirname(self.directory),
                   select=os.path.basename(self.directory))
        return True

    def open(self, app: "App") -> None:
        entry = self.selected()
        if entry is None:
            return
        if entry.name == self.UP:
            self.up()
        elif entry.is_dir:
            self.enter(entry.path)
        else:
            app.act("view_file")

    def back(self, app: "App") -> bool:
        return self.up()

    # -- drawing -------------------------------------------------------------
    def draw(self, app: "App", win, y: int, x: int, h: int, w: int) -> None:
        found = self.entries()
        title = f"Files {theme.glyph('dot')} {self.project.name}"
        window(win, y, x, h, w, title, True,
               truncate(self.relative(self.directory), max(10, w - 10)))
        inner_w = w - 3
        size_w, time_w = 7, 12
        name_w = max(8, inner_w - size_w - time_w)
        theme.paint(win, y + 1, x + 1,
                    ljust(" Name", name_w) + rjust("Size", size_w)
                    + rjust("Modified", time_w - 1) + " ", "panelhead",
                    inner_w)
        body = max(1, h - 3)
        self._body = body
        if self.error:
            theme.paint(win, y + 3, x + 3, truncate(
                f"Cannot read this directory: {self.error}", w - 6), "bad")
            return
        if not found:
            theme.paint(win, y + 3, x + 3, "(empty)", "paneldim")
            return
        self.index = max(0, min(self.index, len(found) - 1))
        self.top = max(min(self.top, self.index), self.index - body + 1, 0)
        for row in range(min(body, len(found) - self.top)):
            i = self.top + row
            entry = found[i]
            selected = i == self.index
            if entry.name == self.UP:
                name, size, when = "..", "UP--DIR", ""
            elif entry.is_dir:
                name, size = entry.name + "/", "<DIR>"
                when = files.modified(entry.mtime)
            else:
                name, size = entry.name, files.human_size(entry.size)
                when = files.modified(entry.mtime)
            if entry.is_link and entry.name != self.UP:
                name += " @"
            role = "cursor" if selected else (
                "panelbright" if entry.is_dir else
                "paneldim" if entry.name.startswith(".") else "panel")
            paint_row(win, y + 2 + row, x + 1, inner_w,
                      [(ljust(" " + name, name_w), role),
                       (rjust(size, size_w), role),
                       (rjust(when, time_w - 1) + " ", role)],
                      "cursor" if selected else "panel")
        theme.scrollbar(win, y + 2, x + w - 1, body, self.top, body,
                        len(found))

    def handle_key(self, app: "App", key) -> bool:
        found = self.entries()
        count = len(found)
        if key in (10, 13, curses.KEY_ENTER, curses.KEY_RIGHT):
            self.open(app)
            return True
        if key == curses.KEY_LEFT:
            self.up()
            return True
        if key in (ord("e"), ord("E")):
            app.act("edit_file")
            return True
        if not count:
            return False
        if key in KEYS_UP:
            self.index = max(0, self.index - 1)
        elif key in KEYS_DOWN:
            self.index = min(count - 1, self.index + 1)
        elif key == curses.KEY_PPAGE:
            self.index = max(0, self.index - self._body)
        elif key == curses.KEY_NPAGE:
            self.index = min(count - 1, self.index + self._body)
        elif key == curses.KEY_HOME:
            self.index = 0
        elif key == curses.KEY_END:
            self.index = count - 1
        else:
            return False
        return True

    def keybar(self, app: "App") -> List[Tuple[str, str]]:
        return [("1", "Help"), ("2", "Reqs"), ("3", "View"), ("4", "Edit"),
                ("5", "Start"), ("6", "Pause"), ("7", ""), ("8", "Shell"),
                ("9", "Run"), ("10", "Quit")]

    def hint(self, app: "App") -> str:
        return ("Enter open  e edit  Left/Bksp up  ! shell here  x run  "
                "Esc menu")


class FileView(View):
    """One file, read-only: text with line numbers, or a hex dump of
    anything that is not text.  It reads the file again when it changes."""

    name = "file"
    TAB = 4

    def __init__(self, project: Project, path: str) -> None:
        self.project = project
        self.path = path
        self.directory = os.path.dirname(path)
        self.top = 0
        self._body = 1
        self._total = 0
        self._text: Optional[files.FileText] = None
        self._stamp: Tuple[float, int] = (-1.0, -1)
        self._rows: Tuple[object, List[DocRow]] = (None, [])

    def current_project(self, app: "App") -> Optional[Project]:
        return self.project

    def text(self) -> files.FileText:
        try:
            info = os.stat(self.path)
            stamp = (info.st_mtime, info.st_size)
        except OSError:
            stamp = (-2.0, -2)
        if self._text is None or stamp != self._stamp:
            self._stamp = stamp
            self._text = files.read_for_view(self.path)
        return self._text

    def rows(self, width: int) -> List[DocRow]:
        found = self.text()
        if self._rows[0] != (found, width):         # laid out once per read
            self._rows = ((found, width), self._layout(found, width))
        return self._rows[1]

    def _layout(self, found: files.FileText, width: int) -> List[DocRow]:
        if found.error:
            return [[(f"Cannot read this file: {found.error}", "bad")]]
        if found.binary:
            rows: List[DocRow] = [[
                (f"Not text: the first {files.human_size(found.shown)} of "
                 f"{files.human_size(found.size)}, as bytes.", "textdim")],
                []]
            rows.extend([[(line[:width], "logagent")]
                         for line in found.lines])
            return rows
        gutter = max(4, len(str(len(found.lines)))) + 1
        room = max(1, width - gutter - 1)
        rows = []
        for number, line in enumerate(found.lines, start=1):
            line = line.expandtabs(self.TAB)
            pieces = [line[i:i + room] for i in range(0, len(line), room)] \
                or [""]
            rows.append([(rjust(str(number), gutter - 1) + " ", "logtime"),
                         (" " + pieces[0], "text")])
            for piece in pieces[1:]:
                rows.append([(" " * gutter, "panel"), (" " + piece, "text")])
        if found.shown < found.size:
            rows.append([])
            rows.append([(f"(the rest, {files.human_size(found.size - found.shown)}"
                          f", is not shown)", "textdim")])
        return rows

    def draw(self, app: "App", win, y: int, x: int, h: int, w: int) -> None:
        name = os.path.relpath(self.path, os.path.dirname(self.project.path))
        found = self.text()
        footer = "" if found.error else files.human_size(found.size)
        window(win, y, x, h, w, truncate(name, max(10, w - 12)), True, footer)
        width = max(1, w - 3)
        rows = self.rows(width)
        body = h - 2
        self._body = body
        self._total = len(rows)
        self.top = max(0, min(self.top, len(rows) - body))
        for i in range(min(body, len(rows) - self.top)):
            paint_row(win, y + 1 + i, x + 1, width, rows[self.top + i])
        theme.scrollbar(win, y + 1, x + w - 1, body, self.top, body,
                        len(rows))

    def handle_key(self, app: "App", key) -> bool:
        if key in (ord("e"), ord("E")):
            app.act("edit_file")
            return True
        top = _scroll(key, self.top, self._body, self._total)
        if top is None:
            return False
        self.top = top
        return True

    def keybar(self, app: "App") -> List[Tuple[str, str]]:
        return [("1", "Help"), ("2", ""), ("3", ""), ("4", "Edit"),
                ("5", ""), ("6", ""), ("7", ""), ("8", "Shell"), ("9", ""),
                ("10", "Quit")]

    def hint(self, app: "App") -> str:
        return "Up/Down PgUp/PgDn scroll  e edit  ! shell here  Bksp back"
