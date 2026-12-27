# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Martin J. Gallagher
"""The views on a real screen: what they show, and how they scroll."""

from __future__ import annotations

import curses
import time

import pytest

from yardarm import model
from yardarm.app import App
from yardarm.store import LOG_AGENT, LOG_EVENT
from yardarm.views import BoardView, LogView, RunLogView, TicketView

from support import (StubScreen, good_design, screen_text, wait_for,
                     with_curses_screen)


@pytest.fixture
def app(ws, engine, settings):
    return App(StubScreen(), ws, engine, settings)


@pytest.fixture
def project(ws):
    with ws.lock:
        return ws.create_project("Todo app", requirements="Reqs.\n",
                                 git=False)


def shot(app, keys=(), rows=36, cols=120):
    """Draw, press ``keys`` (drawing after each), and return the screen."""
    def run(stdscr):
        app.stdscr = stdscr
        app.draw()
        for k in keys:
            app.handle_key(ord(k) if isinstance(k, str) else k)
            app.draw()
        return screen_text(stdscr)
    return with_curses_screen(rows, cols, run)


def put(project, column, title, **fields):
    ticket = project.new_ticket(title)
    for key, value in fields.items():
        setattr(ticket, key, value)
    if column != model.BACKLOG:
        project.move(ticket, column, model.AUTHOR_SYSTEM)
    project.save_ticket(ticket)
    return ticket


def detail(app, project, ticket):
    board = BoardView(project)
    board.select(ticket.id)
    app.views[1:] = [board]
    return shot(app)


def test_the_detail_strip_says_what_happens_next(app, project):
    review = put(project, model.REVIEW, "In review")
    assert "Waiting for you to review it" in detail(app, project, review)
    blocked = put(project, model.BLOCKED, "Stuck")
    project.comment(blocked, model.AUTHOR_AGENT,
                    "Blocked: Which database?\n\nWhat I looked at")
    text = detail(app, project, blocked)
    assert "Blocked: Which database? (c comments" in text
    assert "Agent, " in text
    done = put(project, model.DONE, "Finished")
    assert "Done." in detail(app, project, done)
    waiting = put(project, model.BACKLOG, "Retrying",
                  retry_after=time.time() + 90)
    assert "Retrying in 1m" in detail(app, project, waiting)
    assert "after a failure (y retries now)" in detail(app, project, waiting)
    fresh = put(project, model.BACKLOG, "Fresh")
    assert "the project is paused" in detail(app, project, fresh)
    project.state = model.RUNNING
    assert "Next: designing" in detail(app, project, fresh)
    half = put(project, model.IN_PROCESS, "Half designed",
               design={"summary": "x"}, design_problems=["a", "b"])
    assert "design: 2 gaps" in detail(app, project, half)
    full = put(project, model.IN_PROCESS, "Designed", design=good_design(),
               design_status=model.DESIGN_COMPLETE)
    text = detail(app, project, full)
    assert "design complete" in text and "Next: implementing" in text


def test_a_card_being_worked_on(app, project, engine, script):
    script.add("design", {"final": "x", "sleep": 30})
    ticket = put(project, model.BACKLOG, "Busy one")
    engine.start_project(project)
    engine.tick()
    wait_for(lambda: engine.task_for(project, ticket.id) is not None)
    text = detail(app, project, ticket)
    assert "design" in text
    assert "Designing for" in text and "with stub (run 1)" in text
    app.views[1:] = []
    text = shot(app)
    assert "Running" in text
    engine.shutdown(grace=5)


def test_card_marks(app, project):
    put(project, model.BACKLOG, "Waiting", retry_after=time.time() + 60)
    put(project, model.BACKLOG, "Half", design={"summary": "x"})
    put(project, model.BACKLOG, "Brand new")
    put(project, model.BACKLOG, "Low one", priority="low")
    app.views[1:] = [BoardView(project)]
    text = shot(app)
    assert "retry" in text
    assert "to design" in text


def test_moving_around_the_board(app, project):
    tickets = [put(project, model.BACKLOG, f"Ticket {n}") for n in range(15)]
    put(project, model.TESTING, "Under test")
    board = BoardView(project)
    app.views[1:] = [board]
    shot(app, [curses.KEY_DOWN, "j", "k", curses.KEY_END])
    assert app.ticket() is tickets[-1]
    shot(app, [curses.KEY_HOME])
    assert app.ticket() is tickets[0]
    shot(app, [curses.KEY_NPAGE])
    assert app.ticket() is not tickets[0]
    shot(app, [curses.KEY_PPAGE])
    assert app.ticket() is tickets[0]
    shot(app, [curses.KEY_UP])
    assert app.ticket() is tickets[-1]
    shot(app, [9, 9])
    assert board.column == model.TESTING
    shot(app, [curses.KEY_BTAB, curses.KEY_LEFT, curses.KEY_RIGHT])
    assert board.column == model.IN_PROCESS
    text = shot(app, [curses.KEY_LEFT] * 6)
    assert board.column == model.IN_PROCESS
    assert "empty" in text


def test_the_hint_line_cuts_between_hints(app):
    text = shot(app, cols=80).split("\n")[-2]
    assert "Agents 0/2" in text
    hint = text.split("Agents")[0].rstrip()
    assert hint.endswith(("restart", "plan", "pause", "start", "run",
                          "shell"))


def test_enter_open_stays_in_the_board_hint_on_80_columns(app, project):
    """Hold and cancel come after it: an 80-column strip has room for one."""
    put(project, model.BACKLOG, "A ticket")
    app.views[1:] = [BoardView(project)]
    strip = shot(app, cols=80).split("\n")[-2]
    assert "d done  Enter open" in strip


def test_a_narrow_board(app, project):
    put(project, model.BACKLOG, "A ticket with a long title indeed")
    app.views[1:] = [BoardView(project)]
    text = shot(app, rows=14, cols=60)
    assert "Back" in text and "Done" in text


def test_auto_approve_shows_on_the_board_and_the_list(app, project):
    review = put(project, model.REVIEW, "In review")
    project.auto_approve = True
    text = detail(app, project, review)
    assert "Waiting for you to review it" not in text
    assert "Auto-approve: merged and put in Done once the project runs" \
        in text
    project.state = model.RUNNING
    text = detail(app, project, review)
    assert "Auto-approve: being merged and put in Done." in text
    assert "Auto-approve on  n new" in text          # the board's hint line
    app.views[1:] = []
    assert f"{project.name} (auto-approve)" in shot(app)


def test_the_projects_list_and_its_log(app, ws, project):
    for n in range(40):
        project.log("TA-001", LOG_AGENT if n % 2 else LOG_EVENT,
                    f"line {n} " + "word " * 40)
    with ws.lock:
        for n in range(12):
            ws.create_project(f"Project {n:02d}", git=False)
    view = app.views[0]
    shot(app, [curses.KEY_END, curses.KEY_HOME, curses.KEY_NPAGE,
               curses.KEY_PPAGE])
    assert view.index == 0
    view.select(app, project)
    shot(app, [9, curses.KEY_UP, curses.KEY_PPAGE])
    assert view.focus == "log" and view.log.top is not None
    shot(app, [curses.KEY_DOWN, curses.KEY_NPAGE, curses.KEY_HOME,
               curses.KEY_END])
    assert view.log.top is None
    shot(app, [9])
    assert view.focus == "list"
    text = shot(app)
    assert "line 39" in text
    app.events_only = True
    text = shot(app)
    assert "line 39" not in text and "line 38" in text
    assert "events only" in text


def test_the_full_log(app, project):
    ticket = put(project, model.BACKLOG, "One")
    for n in range(80):
        project.log(ticket.id, LOG_AGENT, f"output {n}")
    project.log("", LOG_EVENT, "not about the ticket")
    app.views[1:] = [LogView(project, ticket.id)]
    text = shot(app)
    assert "output 79" in text and "not about the ticket" not in text
    view = app.view
    shot(app, [curses.KEY_UP, curses.KEY_PPAGE])
    assert view.pane.top is not None
    shot(app, [curses.KEY_END])
    assert view.pane.top is None
    app.views[1:] = [LogView(project)]
    text = shot(app, [curses.KEY_HOME])
    assert "Project created" in text


def test_an_empty_log(app, ws):
    with ws.lock:
        project = ws.create_project("Quiet", git=False)
    project.log_lines.clear()
    app.views[1:] = [LogView(project)]
    assert "Nothing logged yet." in shot(app)


def test_scrolling_a_ticket(app, project):
    ticket = put(project, model.BACKLOG, "Long", design=good_design())
    for n in range(30):
        project.comment(ticket, model.AUTHOR_HUMAN, f"Comment {n}")
    view = TicketView(project, ticket.id)
    app.views[1:] = [view]
    shot(app, ["j", curses.KEY_DOWN, curses.KEY_NPAGE, " "])
    assert view.top > 3
    shot(app, ["k", curses.KEY_PPAGE, curses.KEY_HOME])
    assert view.top == 0
    text = shot(app, [curses.KEY_END])
    assert "Comment 29" in text
    assert not view.handle_key(app, ord("z"))


def test_a_ticket_that_has_gone(app, project):
    ticket = put(project, model.BACKLOG, "Doomed")
    view = TicketView(project, ticket.id)
    app.views[1:] = [view]
    del project.tickets[ticket.id]
    assert "no longer" in shot(app) or app.ticket() is None


def test_a_ticket_with_runs_shows_them(app, project, engine, script):
    ticket = put(project, model.BACKLOG, "Run me")
    engine.start_project(project)
    engine.tick()
    wait_for(lambda: not engine.tasks)
    app.views[1:] = [TicketView(project, ticket.id)]
    text = shot(app, [curses.KEY_END])
    assert "Runs" in text and "design" in text and "complete" in text


def test_a_ticket_says_which_checks_ran(app, project):
    ticket = put(project, model.REVIEW, "Checked")
    app.views[1:] = [TicketView(project, ticket.id)]
    text = shot(app, [curses.KEY_END])
    assert "Checks (0)" in text
    assert "No checks were run: the project has no check command" in text
    project.set_check_override("make check")
    assert "yardarm runs make check itself" in shot(app, [curses.KEY_END])
    ticket.checks = [
        {"time": 1, "command": "make check", "exit": 2, "seconds": 3.0,
         "outcome": "failed", "after": "testing", "runs": "run 3"},
        {"time": 2, "command": "make check", "exit": 0, "seconds": 75.0,
         "outcome": "passed", "after": "the re-test before merging",
         "runs": "run 6"}]
    text = shot(app, [curses.KEY_END])
    assert "Checks (2)" in text
    assert "make check  exit 2" in text and "after testing (run 3)" in text
    assert "after the re-test before merging (run 6)" in text
    # A docs ticket has the manual's check instead.
    docs = put(project, model.REVIEW, "Manual", kind=model.KIND_DOCS)
    app.views[1:] = [TicketView(project, docs.id)]
    assert "Checks (" not in shot(app, [curses.KEY_END])


def test_archived_projects_are_hidden_until_asked_for(app, ws):
    with ws.lock:
        ws.create_project("Alpha", git=False)
        beta = ws.create_project("Beta", git=False)
    beta.set_archived(True)
    text = shot(app, cols=160)
    assert "Projects (1; 1 archived, H shows)" in text
    assert "Beta" not in text.split("Activity")[0]
    assert "a archive" in text and "H show archived" in text
    app.show_archived = True
    text = shot(app, cols=160)
    assert "Projects (2, 1 archived)" in text
    assert "Beta (archived)" in text
    assert "H hide archived" in text
    app.show_archived = False
    with ws.lock:
        ws.projects["alpha"].set_archived(True)
    assert "Every project is archived (2): H shows them." in shot(app)


def test_a_ticket_shows_what_the_code_review_found(app, project):
    ticket = put(project, model.TESTING, "Reviewed")
    ticket.review_pending = True
    app.views[1:] = [TicketView(project, ticket.id)]
    assert "passed testing; the code review is next" in shot(app)
    ticket.review_pending = False
    ticket.findings = [
        {"file": "due.py", "line": 12, "problem": "Name the bad date.",
         "blocking": False, "focus": "security, errors and scope"},
        {"file": "tests/test_due.py", "line": None, "problem": "Mocks the "
         "parser.", "blocking": True, "focus": "the tests"}]
    text = shot(app, rows=90)
    assert "Code review (2 findings, 1 blocking)" in text
    assert "due.py:12  Name the bad date." in text
    assert "blocking tests/test_due.py  Mocks the parser." in text


def test_a_whole_manual_ticket_shows_its_outline(app, project):
    ticket = put(project, model.IN_PROCESS, "Manual: write the first edition")
    ticket.kind, ticket.whole_manual = model.KIND_DOCS, True
    app.views[1:] = [TicketView(project, ticket.id)]
    assert "Not outlined yet" in shot(app, rows=90)
    ticket.outline = {"story": "Ann plans a trip.", "parts": [
        {"title": "Getting Started", "file": "parts/1.md", "chapters": [
            {"file": "chapters/01-a.md", "title": "First Steps"},
            {"file": "chapters/02-b.md", "title": "Lists"}]}]}
    ticket.chapters_done = ["chapters/01-a.md"]
    text = shot(app, rows=90)
    assert "Outline (1 of 2 chapters written)" in text
    assert "Worked story: Ann plans a trip." in text
    assert "√ First Steps  (chapters/01-a.md)" in text
    assert "· Lists  (chapters/02-b.md)" in text


def test_the_run_log(app, project, tmp_path):
    ticket = put(project, model.BACKLOG, "One")
    path = tmp_path / "run.log"
    view = RunLogView(project, ticket.id, str(path), "Run")
    app.views[1:] = [view]
    assert "(no output yet)" in shot(app)
    path.write_text("# started\n" + "\n".join(f"out {n} " + "x" * 200
                                               for n in range(100)))
    text = shot(app)
    assert "out 99" in text
    shot(app, [curses.KEY_UP, "k", curses.KEY_PPAGE])
    assert view.top is not None
    shot(app, ["j", curses.KEY_DOWN, curses.KEY_NPAGE])
    shot(app, [curses.KEY_HOME])
    assert view.top == 0
    shot(app, [curses.KEY_END])
    assert view.top is None
    assert not view.handle_key(app, ord("z"))
    assert app.ticket() is ticket


def test_every_lane_is_in_ticket_number_order(app, project, engine):
    """Priority decides what is worked on first, not where a card is."""
    put(project, model.BACKLOG, "Low", priority="low")
    put(project, model.BACKLOG, "Normal")
    put(project, model.BACKLOG, "High", priority="high")
    board = BoardView(project)
    assert [t.number for t in board.cards(model.BACKLOG)] == [1, 2, 3]
    assert [t.number for t in engine.candidates(project)] == [3, 2, 1]
    for column in model.COLUMN_KEYS[1:]:
        for ticket in reversed(list(project.tickets.values())):
            project.move(ticket, column, model.AUTHOR_SYSTEM)
        assert [t.number for t in board.cards(column)] == [1, 2, 3], column
    # The cancelled stay at the foot of Done, in order among themselves.
    for number in (3, 1):
        ticket = next(t for t in project.tickets.values()
                      if t.number == number)
        project.move(ticket, model.CANCELLED, model.AUTHOR_SYSTEM)
    assert [t.number for t in board.cards(model.DONE)] == [2, 1, 3]
