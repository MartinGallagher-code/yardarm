# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Martin J. Gallagher
"""The application: what the keys and the menus do, and what the screen
shows.  Only the dialogs and the terminal are stand-ins."""

from __future__ import annotations

import curses
import os
import shlex
import shutil
import sys

import pytest

from yardarm import app as app_module
from yardarm import config, model, theme
from yardarm.app import App, FKEYS, LETTERS, MENUS, main
from yardarm.store import Project
from yardarm.views import (BoardView, FilesView, FileView, LogView,
                             ProjectsView, RunLogView, TicketView)

from support import (ScriptedDialogs, StubScreen, good_design, screen_text,
                     script_keys, wait_for, with_curses_screen)


@pytest.fixture
def app(ws, engine, settings):
    return App(StubScreen(), ws, engine, settings)


def project_with_board(app, name="Todo app"):
    with app.ws.lock:
        project = app.ws.create_project(name, requirements="A todo app.\n",
                                        git=False)
    app.views[0].select(app, project)
    app.views.append(BoardView(project))
    return project


def ticket_in(project, column, title="A ticket", **fields):
    ticket = project.new_ticket(title)
    for key, value in fields.items():
        setattr(ticket, key, value)
    if column != model.BACKLOG:
        project.move(ticket, column, model.AUTHOR_SYSTEM)
    project.save_ticket(ticket)
    return ticket


def key(app, *keys):
    for k in keys:
        app.handle_key(ord(k) if isinstance(k, str) else k)


# ---------------------------------------------------------------------------
# The wiring
# ---------------------------------------------------------------------------

def test_every_named_action_exists(app):
    actions = app.actions()
    for entry in MENUS:
        for item in entry["items"]:
            if "name" in item:
                assert item["name"] in actions, item
    for keys in FKEYS.values():
        for name in keys.values():
            assert name in actions, name
    for name in LETTERS.values():
        assert name in actions, name


def test_menu_hotkeys_are_unique_within_a_menu():
    from yardarm import theme as th
    bar = [th.hotkey_letter(entry["label"]) for entry in MENUS]
    assert len([b for b in bar if b]) == len({b for b in bar if b})
    for entry in MENUS:
        letters = [th.hotkey_letter(item["label"])
                   for item in entry["items"] if not item.get("sep")]
        assert all(letters), entry["name"]
        assert len(letters) == len(set(letters)), entry["name"]


def test_fkeys_match_each_views_keybar(app, ws):
    with ws.lock:
        project = ws.create_project("P", git=False)
    ticket = project.new_ticket("T")
    for view in (ProjectsView(), BoardView(project),
                 TicketView(project, ticket.id), LogView(project),
                 FilesView(project),
                 FileView(project, project.requirements_file)):
        labels = dict(view.keybar(app))
        for number, action in FKEYS[view.name].items():
            assert labels.get(str(number)), (view.name, number, action)


# ---------------------------------------------------------------------------
# Projects
# ---------------------------------------------------------------------------

def test_new_project(app, monkeypatch, ws):
    script = ScriptedDialogs(monkeypatch, prompt=["Todo app", ...],
                             menu=[0], edit=["# Todo\nLists and dates.\n"])
    key(app, "n")
    project = ws.sorted_projects()[0]
    assert project.name == "Todo app"
    assert project.key == "TA"
    assert os.path.isdir(project.path)
    assert project.requirements == "# Todo\nLists and dates.\n"
    assert isinstance(app.view, BoardView) and app.view.project is project
    assert "created" in app.message
    assert script.kinds() == ["prompt", "prompt", "menu", "edit"]


def test_new_project_with_another_agent_and_key(app, monkeypatch, ws,
                                                settings):
    settings.profiles["zzz"] = settings.profiles["stub"]
    # The default first, then the rest by name: stub, claude, codex, zzz.
    ScriptedDialogs(monkeypatch, prompt=["Billing", "b-1!"], menu=[3],
                    edit=[None])
    app.act("new_project")
    project = ws.sorted_projects()[0]
    assert project.key == "B1"
    assert project.agent == "zzz"
    assert not project.requirements_written()


@pytest.mark.parametrize("answers", [[None], ["  "], ["Name", None]])
def test_new_project_given_up(app, monkeypatch, ws, answers):
    ScriptedDialogs(monkeypatch, prompt=answers)
    app.act("new_project")
    assert ws.projects == {}


def test_actions_need_something_to_act_on(app, monkeypatch):
    ScriptedDialogs(monkeypatch)
    key(app, "s")
    assert "Choose a project first" in app.message
    project_with_board(app)
    key(app, "c")
    assert "No ticket here" in app.message


def test_start_pause_restart(app, monkeypatch, script):
    project = project_with_board(app)
    key(app, "s")
    assert project.state == model.RUNNING
    key(app, "s")
    assert "already running" in app.message
    ScriptedDialogs(monkeypatch, confirm=[True])
    key(app, "p")
    assert project.state == model.PAUSED
    key(app, "p")
    assert "already paused" in app.message
    key(app, "R")
    assert project.state == model.RUNNING


def test_pause_asks_about_running_work(app, monkeypatch, engine, script):
    script.add("design", {"final": "x", "sleep": 30})
    project = project_with_board(app)
    project.new_ticket("Slow one")
    engine.start_project(project)
    engine.tick()
    scripted = ScriptedDialogs(monkeypatch, menu=[0])
    app.act("pause")
    assert "1 run stopped" in app.message
    assert "Pause Todo app" in scripted.seen[0][1]
    engine.shutdown(grace=5)


def test_restart_can_be_refused(app, monkeypatch):
    project = project_with_board(app)
    ScriptedDialogs(monkeypatch, confirm=[False])
    app.act("restart")
    assert project.state == model.PAUSED


def test_plan(app, monkeypatch, engine, script):
    project = project_with_board(app)
    ScriptedDialogs(monkeypatch)
    key(app, "P")
    assert engine.planning(project)
    key(app, "P")
    assert "already going" in app.message
    engine.shutdown(grace=10)


QUESTIONS = [{"question": "Should a due date carry a time?",
              "why": "Times need a time zone."},
             {"question": "Can a todo be in two lists?", "why": ""}]


def test_waiting_questions_are_answered_with_p(app, monkeypatch, engine,
                                               script, settings):
    settings.questions = True
    project = project_with_board(app)
    key(app, "P")
    assert "reading Todo app's requirements" in app.message
    wait_for(lambda: not engine.planning(project), what="planning")
    project.set_questions(QUESTIONS)
    scripted = ScriptedDialogs(monkeypatch, menu=[0],
                               prompt=["Dates only.", None])
    key(app, "P")
    menu = scripted.seen[0]
    assert menu[1] == "Questions · Todo app"
    assert "2 questions" in menu[3] and "Decisions" in menu[3]
    first = scripted.seen[1]
    assert first[1] == "Question 1 of 2"
    assert "Should a due date carry a time?" in first[4]
    assert "Why it matters: Times need a time zone." in first[4]
    assert "Blank skips it. Esc plans with the answers so far." in first[4]
    assert app.message == ("1 answer added to the requirements; planning "
                           "tickets for Todo app with stub.")
    assert "Dates only." in project.requirements
    assert project.questions() == []
    wait_for(lambda: not engine.planning(project), what="planning")
    assert [c["stage"] for c in script.calls()] == ["questions", "plan",
                                                    "plan"]
    engine.shutdown(grace=10)


def test_questions_can_wait_or_be_passed_over(app, monkeypatch, engine,
                                              script):
    project = project_with_board(app)
    project.set_questions(QUESTIONS)
    ScriptedDialogs(monkeypatch, menu=[None])
    app.act("plan")
    assert "The questions wait" in app.message
    assert project.questions() == QUESTIONS
    ScriptedDialogs(monkeypatch, menu=[1])
    app.act("plan")
    assert app.message == "Planning tickets for Todo app with stub."
    assert project.questions() == []
    assert "## Decisions" not in project.requirements
    wait_for(lambda: not engine.planning(project), what="planning")
    engine.shutdown(grace=10)


def test_questions_that_arrive_open_by_themselves_once(app, monkeypatch):
    project = project_with_board(app)
    project.set_questions(QUESTIONS)
    scripted = ScriptedDialogs(monkeypatch, menu=[2])
    app.offer_questions()
    assert scripted.seen[0][0] == "menu"
    app.offer_questions()                    # not again for the same ones
    assert len(scripted.seen) == 1
    # Questions from before yardarm opened wait for P.
    project.set_questions(QUESTIONS)
    app.opened = project.questions_asked() + 1
    app.offer_questions()
    assert len(scripted.seen) == 1


def test_plan_warns_about_empty_requirements(app, monkeypatch, ws, engine):
    with ws.lock:
        project = ws.create_project("Empty", git=False)
    app.views[0].select(app, project)
    ScriptedDialogs(monkeypatch, confirm=[False])
    app.act("plan")
    assert not engine.planning(project)


def test_requirements_in_the_built_in_editor(app, monkeypatch):
    project = project_with_board(app)
    ScriptedDialogs(monkeypatch, edit=["New requirements.\n"])
    key(app, "r")
    assert project.requirements == "New requirements.\n"
    ScriptedDialogs(monkeypatch, edit=[None])
    key(app, "r")
    assert project.requirements == "New requirements.\n"


def test_requirements_in_an_outside_editor(app, monkeypatch, settings):
    project = project_with_board(app)
    for name in ("def_prog_mode", "endwin", "reset_prog_mode", "curs_set"):
        monkeypatch.setattr(curses, name, lambda *a: None)
    settings.editor = shlex.join(
        [sys.executable, "-c",
         "import sys; open(sys.argv[1], 'a').write('More.\\n')"])
    app.act("requirements")
    assert project.requirements == "A todo app.\nMore.\n"
    assert "saved" in app.message
    settings.editor = "yardarm-no-such-editor"
    scripted = ScriptedDialogs(monkeypatch)
    app.act("requirements")
    assert scripted.messages()[0][1] == "Editor"


def test_conventions_are_edited_with_c(app, monkeypatch):
    project = project_with_board(app)
    assert "## Stack" in project.conventions()
    ScriptedDialogs(monkeypatch, edit=["# Todo: conventions\n\nUse tabs."])
    key(app, "C")
    assert project.conventions() == "# Todo: conventions\n\nUse tabs.\n"
    assert "AGENTS.md saved" in app.message
    log = [line.text for line in project.log_snapshot()]
    assert "Conventions updated (AGENTS.md)" in log
    ScriptedDialogs(monkeypatch, edit=[None])
    key(app, "C")
    assert project.conventions().endswith("Use tabs.\n")


def test_a_project_without_conventions_is_offered_them(app, monkeypatch):
    project = project_with_board(app)
    os.remove(project.conventions_file)
    scripted = ScriptedDialogs(monkeypatch, confirm=[False])
    app.act("conventions")
    assert not os.path.exists(project.conventions_file)
    assert "no AGENTS.md yet" in str(scripted.seen)
    ScriptedDialogs(monkeypatch, confirm=[True], edit=[None])
    app.act("conventions")
    assert "## Done means" in project.conventions()
    log = [line.text for line in project.log_snapshot()]
    assert "Conventions file made: workspace/AGENTS.md" in log


def test_agent_and_parallel(app, monkeypatch, settings):
    settings.profiles["zzz"] = settings.profiles["stub"]
    project = project_with_board(app)
    scripted = ScriptedDialogs(monkeypatch, menu=[3], prompt=["3", "2"])
    app.act("agent")
    assert project.agent == "zzz"
    app.act("parallel")
    assert project.parallel == 3
    assert project.fan_out == 2
    assert "tickets of" in str(scripted.seen[1])
    assert "testers" in str(scripted.seen[2])
    assert "up to 3 tickets at once, 2 testers a ticket" in app.message
    ScriptedDialogs(monkeypatch, menu=[0], prompt=["many"])
    app.act("agent")
    assert project.agent == ""
    app.act("parallel")
    assert "not a number" in app.message
    assert project.parallel == 3
    # A tester count that is not a number leaves the testers as they were;
    # one past the most is held to it.
    ScriptedDialogs(monkeypatch, prompt=["2", "few"])
    app.act("parallel")
    assert project.parallel == 2 and project.fan_out == 2
    assert "the testers were not a number" in app.message
    ScriptedDialogs(monkeypatch, prompt=["2", "99"])
    app.act("parallel")
    assert project.fan_out == 8


def test_an_agent_for_each_stage(app, monkeypatch, settings):
    settings.profiles["zzz"] = settings.profiles["stub"]
    project = project_with_board(app)
    # By stage... is the last choice; then test, then zzz; Esc, Esc.
    scripted = ScriptedDialogs(monkeypatch, menu=[4, 3, 4, None])
    app.act("agent")
    assert project.stage_agents == {"test": "zzz"}
    assert "test now runs with" in app.message
    stages = scripted.seen[1][2]
    assert stages[1].startswith("Design review")
    assert stages[3].startswith("Test") and "the project's agent" in stages[3]
    assert "(no choice of its own)" in scripted.seen[2][2][0]
    # The list now says the project chose it; the no-choice entry clears it.
    scripted = ScriptedDialogs(monkeypatch, menu=[4, 3, 0, None])
    app.act("agent")
    assert "this project's choice" in scripted.seen[1][2][3]
    assert project.stage_agents == {}
    # A stage of the settings' is named as such.
    settings.stage_agents["design"] = "zzz"
    scripted = ScriptedDialogs(monkeypatch, menu=[4, None])
    app.act("agent")
    assert "the settings' use_design" in scripted.seen[1][2][0]
    # Choosing the project's agent says which stages keep their own.
    project.stage_agents["test"] = "zzz"
    ScriptedDialogs(monkeypatch, menu=[0])
    app.act("agent")
    assert "except where a stage has its own (test)" in app.message


def test_auto_approve_asks_before_it_goes_on(app, monkeypatch, settings):
    project = project_with_board(app)
    scripted = ScriptedDialogs(monkeypatch, confirm=[False, True])
    app.act("auto_approve")
    assert not project.auto_approve                 # No keeps it off
    assert "tester's PASS is the approval" in str(scripted.seen[0])
    app.act("auto_approve")
    assert project.auto_approve
    assert "auto-approve on" in app.message
    assert "(s starts the project)" in app.message
    entry = [i for i in app._menu_items(1) if i.get("name") == "auto_approve"]
    assert entry and entry[0]["checked"]
    # Off needs no question; it is saved with the project either way.
    app.act("auto_approve")
    assert not project.auto_approve
    assert "auto-approve off" in app.message
    assert len(scripted.seen) == 2
    assert type(project)(project.path).load().auto_approve is False


def test_projects_list_moves_and_opens(app, ws):
    with ws.lock:
        ws.create_project("Alpha", git=False)
        ws.create_project("Beta", git=False)
    view = app.view
    assert view.current_project(app).name == "Alpha"
    key(app, curses.KEY_DOWN)
    assert view.current_project(app).name == "Beta"
    key(app, curses.KEY_DOWN)
    assert view.current_project(app).name == "Alpha"
    key(app, 10)
    assert isinstance(app.view, BoardView)
    assert app.view.project.name == "Alpha"
    key(app, curses.KEY_BACKSPACE)
    assert isinstance(app.view, ProjectsView)
    key(app, "l")
    assert isinstance(app.view, LogView)
    key(app, "q")
    key(app, 9)
    assert view.focus == "log"


# ---------------------------------------------------------------------------
# Tickets
# ---------------------------------------------------------------------------

def test_new_ticket(app, monkeypatch):
    project = project_with_board(app)
    ScriptedDialogs(monkeypatch, prompt=["Add due dates"],
                    edit=["Each todo gets a date."], menu=[1])
    key(app, "n")
    ticket = project.tickets["TA-001"]
    assert ticket.title == "Add due dates"
    assert ticket.description == "Each todo gets a date."
    assert ticket.priority == "high"
    assert ticket.column == model.BACKLOG
    assert app.ticket() is ticket
    assert "once you start the project" in app.message


def test_new_ticket_without_a_description(app, monkeypatch):
    project = project_with_board(app)
    ScriptedDialogs(monkeypatch, prompt=["One"], edit=[None],
                    confirm=[True], menu=[None])
    app.act("new_ticket")
    assert project.tickets["TA-001"].description == ""
    assert project.tickets["TA-001"].priority == "normal"
    ScriptedDialogs(monkeypatch, prompt=["Two"], edit=[None],
                    confirm=[False])
    app.act("new_ticket")
    assert len(project.tickets) == 1


def test_edit_ticket(app, monkeypatch):
    project = project_with_board(app)
    ticket = ticket_in(project, model.BACKLOG, "Old")
    ScriptedDialogs(monkeypatch, prompt=["New", None], edit=[None], menu=[0])
    key(app, "e")
    assert ticket.title == "New"
    assert ticket.priority == "high"
    assert ticket.depends_on == []
    assert app.message == f"{ticket.id} saved."


def test_edit_says_what_a_ticket_waits_for(app, monkeypatch):
    project = project_with_board(app)
    first = ticket_in(project, model.REVIEW, "Foundations")
    ticket = ticket_in(project, model.BACKLOG, "On top")
    app.view.select(ticket.id)
    scripted = ScriptedDialogs(
        monkeypatch, prompt=[..., f"{first.id.lower()}, ZZ-001"],
        edit=[None], menu=[None])
    key(app, "e")
    assert ticket.depends_on == [first.id]
    assert "left out: ZZ-001 is not a ticket" in app.message
    assert scripted.seen[-1][1] == f"{ticket.id} depends on"
    # The board and the ticket say what it waits for.
    text = draw(app)
    assert "waits" in text and f"{ticket.id}◄" in text
    assert f"Waits for {first.id} (Review) to be Done" in text
    app.views.pop()
    text = draw(app, TicketView(project, ticket.id))
    assert f"Depends on {first.id} Review" in text
    # Waiting in Blocked, it says where it goes back to.
    ticket.waiting, ticket.wait_from = True, model.BACKLOG
    project.move(ticket, model.BLOCKED, model.AUTHOR_SYSTEM)
    text = draw(app, TicketView(project, ticket.id))
    assert "goes back to Backlog by itself" in text


def test_notes_and_comments(app, monkeypatch):
    project = project_with_board(app)
    ticket = ticket_in(project, model.BACKLOG)
    ScriptedDialogs(monkeypatch, edit=["Use SQLite.", "Looks good.", "  "])
    key(app, "a", "c", "c")
    assert [n["text"] for n in ticket.notes] == ["Use SQLite."]
    assert [c["text"] for c in ticket.comments] == ["Looks good."]
    assert ticket.comments[0]["author"] == model.AUTHOR_HUMAN


def test_a_comment_on_review_can_send_it_back(app, monkeypatch):
    project = project_with_board(app)
    ticket = ticket_in(project, model.REVIEW)
    app.view.select(ticket.id)
    scripted = ScriptedDialogs(monkeypatch, edit=["The date format is off."],
                               menu=[1])
    app.act("comment")
    assert ticket.column == model.IN_PROCESS
    assert "Review" in scripted.seen[-1][3]
    assert app.ticket() is ticket


def test_move_shift_and_done(app, monkeypatch):
    project = project_with_board(app)
    ticket = ticket_in(project, model.TESTING)
    app.view.select(ticket.id)
    ScriptedDialogs(monkeypatch, menu=[3, None])
    key(app, "m")
    assert ticket.column == model.REVIEW
    assert app.ticket() is ticket
    key(app, "m")
    assert ticket.column == model.REVIEW
    key(app, "d")
    assert ticket.column == model.DONE
    key(app, "d")
    assert "Only a ticket in Review" in app.message
    key(app, ">")
    assert ticket.column == model.DONE
    key(app, "<", ",")
    assert ticket.column == model.REVIEW
    app.handle_key(curses.KEY_SLEFT)
    assert ticket.column == model.TESTING
    app.handle_key(curses.KEY_SRIGHT)
    assert ticket.column == model.REVIEW
    assert ticket.history[-1]["actor"] == model.AUTHOR_HUMAN


def test_moving_a_running_ticket_asks(app, monkeypatch, engine, script):
    script.add("design", {"final": "x", "sleep": 30})
    project = project_with_board(app)
    ticket = ticket_in(project, model.BACKLOG)
    engine.start_project(project)
    engine.tick()
    app.view.select(ticket.id)
    scripted = ScriptedDialogs(monkeypatch, confirm=[False, True])
    key(app, ">")
    assert ticket.column == model.BACKLOG
    assert "designing" in scripted.seen[0][2]
    key(app, ">")
    assert ticket.column == model.IN_PROCESS
    engine.pause_project(project, stop_running=True)
    engine.shutdown(grace=5)


def test_priority(app, monkeypatch):
    project = project_with_board(app)
    ticket = ticket_in(project, model.BACKLOG)
    key(app, "+")
    assert ticket.priority == "high"
    key(app, "+")
    assert ticket.priority == "high"
    key(app, "-", "-")
    assert ticket.priority == "low"
    ScriptedDialogs(monkeypatch, menu=[1])
    app.act("priority")
    assert ticket.priority == "normal"


def test_design_field(app, monkeypatch):
    project = project_with_board(app)
    ticket = ticket_in(project, model.BACKLOG)
    goals = [spec.key for spec in model.DESIGN_FIELDS].index("goals")
    scripted = ScriptedDialogs(monkeypatch, menu=[goals],
                               edit=["- one\n- two"])
    key(app, "f")
    assert ticket.design["goals"] == ["one", "two"]
    assert "gap" in app.message
    # Fill everything in by hand, the list fields as lines of "- ".
    design = good_design()
    for index, spec in enumerate(model.DESIGN_FIELDS):
        value = design[spec.key]
        text = "\n".join(f"- {v}" for v in value) \
            if isinstance(value, list) else value
        scripted = ScriptedDialogs(monkeypatch, menu=[index], edit=[text])
        app.act("design_field")
    assert ticket.design_complete
    assert "complete" in app.message
    # The menu marks each field done or not.
    scripted = ScriptedDialogs(monkeypatch, menu=[None])
    app.act("design_field")
    assert all(label.startswith(theme.glyph("check"))
               for label in scripted.seen[0][2])


def test_redesign(app, monkeypatch):
    project = project_with_board(app)
    ticket = ticket_in(project, model.REVIEW, design=good_design(),
                       design_status=model.DESIGN_COMPLETE)
    app.view.select(ticket.id)
    ScriptedDialogs(monkeypatch, confirm=[False, True])
    key(app, "D")
    assert ticket.design_complete
    key(app, "D")
    assert not ticket.design_complete
    assert "back in the Backlog" in app.message


def test_ticket_view_and_output(app, monkeypatch, engine, script):
    project = project_with_board(app)
    ticket = ticket_in(project, model.BACKLOG)
    ScriptedDialogs(monkeypatch)
    key(app, "o")
    assert "No agent has worked" in app.message
    engine.start_project(project)
    engine.tick()
    engine.shutdown(grace=10)
    key(app, 10)
    assert isinstance(app.view, TicketView)
    key(app, 10)
    assert isinstance(app.view, TicketView)
    key(app, "o")
    assert isinstance(app.view, RunLogView)
    assert app.view.path.endswith("01-design.log")
    key(app, curses.KEY_BACKSPACE, curses.KEY_BACKSPACE)
    assert isinstance(app.view, BoardView)
    assert app.ticket() is ticket


def test_choosing_among_runs(app, monkeypatch):
    project = project_with_board(app)
    ticket = ticket_in(project, model.BACKLOG)
    ticket.runs = [{"n": 1, "stage": "design", "log": "runs/a.log"},
                   {"n": 2, "stage": "implement", "log": "runs/b.log"}]
    ScriptedDialogs(monkeypatch, menu=[1, None])
    app.act("output")
    assert app.view.path.endswith("a.log")
    app.act("back")
    app.act("output")
    assert isinstance(app.view, BoardView)


def test_views_and_navigation(app, monkeypatch):
    project = project_with_board(app)
    ticket = ticket_in(project, model.BACKLOG)
    key(app, "v")
    assert app.events_only
    key(app, "v")
    assert not app.events_only
    app.act("ticket_log")
    assert isinstance(app.view, LogView) and app.ticket() is ticket
    app.act("log")
    assert isinstance(app.view, LogView)
    app.act("board")
    assert isinstance(app.view, BoardView) and len(app.views) == 2
    app.act("projects")
    assert len(app.views) == 1
    app.act("back")
    assert len(app.views) == 1
    app.act("board")
    app.act("board")
    assert len(app.views) == 2


def test_fkeys_and_quit(app, monkeypatch, engine, script):
    scripted = ScriptedDialogs(monkeypatch, confirm=[True, True])
    app.handle_key(curses.KEY_F1)
    assert scripted.seen[-1][0] == "help"
    app.handle_key(curses.KEY_F10)
    assert not app.running
    app.running = True
    app.handle_key(3)
    assert not app.running
    assert scripted.kinds() == ["help", "confirm", "confirm"]


def test_quitting_always_asks_first(app, monkeypatch):
    """With nothing running, F10, Ctrl-C and Exit still ask; No stays."""
    scripted = ScriptedDialogs(monkeypatch, confirm=[False, False, False])
    app.handle_key(curses.KEY_F10)
    app.handle_key(3)
    app.act("quit")
    assert app.running
    assert [entry[0] for entry in scripted.seen] == ["confirm"] * 3
    assert all("Quit yardarm?" in str(entry) for entry in scripted.seen)


def test_the_quit_question_defaults_to_no(monkeypatch):
    """Enter alone, Esc, N or Ctrl-C in the question keep yardarm open."""
    from yardarm import dialogs
    for keys in ([10], [27], ["n"], [3]):
        script_keys(monkeypatch, keys)
        assert not with_curses_screen(
            30, 100, lambda s: dialogs.confirm(s, "Quit", "Quit yardarm?"))
    script_keys(monkeypatch, ["y"])
    assert with_curses_screen(
        30, 100, lambda s: dialogs.confirm(s, "Quit", "Quit yardarm?"))


def test_quitting_with_runs_going_asks(app, monkeypatch, engine, script):
    script.add("design", {"final": "x", "sleep": 30})
    project = project_with_board(app)
    project.new_ticket("Slow")
    engine.start_project(project)
    engine.tick()
    ScriptedDialogs(monkeypatch, confirm=[False, True])
    app.act("quit")
    assert app.running
    app.act("quit")
    assert not app.running
    engine.shutdown(grace=5)


def test_choosing_colours_previews_and_esc_goes_back(app, monkeypatch,
                                                   settings):
    config.ensure_config()
    shown = []
    monkeypatch.setattr(app, "draw", lambda: shown.append(theme.current))
    paper = theme.names().index("paper")
    scripted = ScriptedDialogs(monkeypatch, menu=[paper])
    app.act("colours")
    assert shown == theme.names()[:paper + 1]      # each one, on the way
    assert "dark text on a light ground" in scripted.seen[0][2][paper]
    assert settings.scheme == theme.current == "paper"
    assert config.load().scheme == "paper"
    # Esc: back to the scheme it had, nothing saved.
    original = ScriptedDialogs.__dict__["_menu"]

    def wander_then_escape(self, stdscr, title, options, keys=None, text="",
                           start=0, on_move=None):
        on_move(0)
        on_move(2)
        return None
    monkeypatch.setattr(ScriptedDialogs, "_menu", wander_then_escape)
    ScriptedDialogs(monkeypatch)
    app.act("colours")
    assert settings.scheme == theme.current == "paper"
    assert config.load().scheme == "paper"
    monkeypatch.setattr(ScriptedDialogs, "_menu", original)
    theme.init()


def test_bad_recolourings_are_said(app, monkeypatch, settings):
    settings.colours = {"": {"text": "grean"}}
    ScriptedDialogs(monkeypatch, menu=[0])
    app.act("colours")
    assert "[colours] in the settings: text: no colour called 'grean'" in \
        app.message
    settings.colours = {}
    theme.init()


def test_colours_and_settings(app, monkeypatch, settings):
    config.ensure_config()
    scripted = ScriptedDialogs(monkeypatch,
                               menu=[theme.names().index("midnight")])
    app.act("colours")
    assert settings.scheme == "midnight"
    assert config.load().scheme == "midnight"
    path = config.config_path()
    text = open(path, encoding="utf-8").read().replace(
        "max_parallel = 2", "max_parallel = 7")
    root = settings.root
    scripted = ScriptedDialogs(monkeypatch, edit=[text])
    app.act("settings")
    assert settings.max_parallel == 7
    assert settings.root == root
    assert "reloaded" in app.message
    assert scripted.kinds() == ["edit"]
    app.act("about")


def test_the_menu_bar(app, monkeypatch):
    project_with_board(app)
    monkeypatch.setattr(app, "draw", lambda: None)
    scripted = ScriptedDialogs(monkeypatch, dropdown=[
        app_module.dialogs.NEXT_MENU, app_module.dialogs.PREVIOUS_MENU,
        "events_only"])
    app.stdscr.keys = []
    app.handle_key(27)
    assert app.events_only
    first, second, third = (entry[1] for entry in scripted.seen)
    # On a board with no ticket, the Ticket menu's ticket actions are off.
    assert any(item.get("name") == "comment" and item.get("disabled")
               for item in second)
    assert app._open_menu is None
    # Esc then a letter opens that menu.
    scripted = ScriptedDialogs(monkeypatch, dropdown=[None])
    app.stdscr.keys = [ord("v")]
    app.handle_key(27)
    assert scripted.seen[0][2] == app_module.menu_layout()[3][0]


def test_the_ticket_menu_is_on_the_bar_only_on_the_board(app, monkeypatch):
    project = project_with_board(app)
    ticket = project.new_ticket("T")
    names = [m["name"] for m in app.menus()]
    assert names == [m["name"] for m in MENUS]          # on the board
    others = [ProjectsView(), LogView(project), TicketView(project,
                                                           ticket.id)]
    for view in others:
        app.views.append(view)
        assert "ticket" not in [m["name"] for m in app.menus()], view.name
        # Alt+T opens nothing, and the bar is laid out without it.
        scripted = ScriptedDialogs(monkeypatch, dropdown=[None])
        app.stdscr.keys = [ord("t")]
        monkeypatch.setattr(app, "draw", lambda: None)
        app.handle_key(27)
        assert scripted.seen == []
        spans = app_module.menu_layout(app.menus())
        view_at = [m["name"] for m in app.menus()].index("view")
        assert spans[view_at][0] == app_module.menu_layout()[2][0]
        # Esc on its own opens the Project menu (or ≡ on the projects
        # list), never a ticket's.
        scripted = ScriptedDialogs(monkeypatch, dropdown=[None])
        app.stdscr.keys = []
        app.handle_key(27)
        first = scripted.seen[0][1]
        assert not any(item.get("name") == "comment" for item in first)
        app.views.pop()


def test_the_ticket_menu_answers_the_arrows_with_no_ticket(app, monkeypatch):
    """On a board with no ticket chosen, only New ticket can be used; the
    arrows still walk the whole Ticket menu."""
    project_with_board(app)
    assert app.ticket() is None
    at = [m["name"] for m in app.menus()].index("ticket")
    items = app._menu_items(at)
    assert [i["name"] for i in items if "name" in i
            and not i.get("disabled")] == ["new_ticket"]
    drawn: list = []
    real = app_module.dialogs.theme.paint_caption

    def caption(win, y, x, text, role, hot):
        drawn.append((text, role))
        return real(win, y, x, text, role, hot)

    monkeypatch.setattr(app_module.dialogs.theme, "paint_caption", caption)
    keys = [curses.KEY_DOWN] * 4 + [10, curses.KEY_HOME, 10]
    script_keys(monkeypatch, keys)
    chosen = with_curses_screen(
        36, 120, lambda s: app_module.dialogs.dropdown(s, items, 1, 10))
    assert chosen == "new_ticket"
    under_cursor = [text for text, role in drawn if role == "menuseldim"]
    assert under_cursor[:4] == [i["label"] for i in items[1:5]]


# ---------------------------------------------------------------------------
# On a real screen
# ---------------------------------------------------------------------------

def draw(app, view=None, keys=()):
    """The screen, drawn once, then again after ``keys``."""
    def run(stdscr):
        app.stdscr = stdscr
        if view is not None:
            app.views.append(view)
        app.draw()
        for k in keys:
            app.handle_key(k)
        app.draw()
        return screen_text(stdscr)
    return with_curses_screen(36, 120, run)


def test_the_screen_with_no_projects(app):
    text = draw(app)
    lines = text.split("\n")
    assert "Project" in lines[0] and "View" in lines[0]
    assert "Ticket" not in lines[0]           # on the board only (DB-040)
    assert "Projects (0)" in text
    assert "1Help" in lines[-1] and "10Quit" in lines[-1]
    assert "Agents 0/2" in lines[-2]


def test_the_screen_with_a_board(app, ws, engine, script):
    project = project_with_board(app)
    a = ticket_in(project, model.REVIEW, "Ready to look at")
    ticket_in(project, model.BLOCKED, "Stuck on something", priority="high")
    ticket_in(project, model.DONE, "Finished work")
    app.views[-1] = BoardView(project)
    text = draw(app)
    for words in ("Backlog", "In Process", "Testing", "Review 1",
                  "Blocked 1", "Done 1", "Ready to look at", "help",
                  a.id):
        assert words in text, words
    # The board opens on the first column with cards in it.
    assert app.ticket() is a
    app.views.pop()
    text = draw(app)
    assert "Todo app" in text and "Paused" in text


def test_the_screen_of_a_ticket(app, ws):
    project = project_with_board(app)
    ticket = ticket_in(project, model.BACKLOG, "Add due dates",
                       description="Each todo gets a date.")
    project.comment(ticket, model.AUTHOR_HUMAN, "Keep it simple.")
    project.note(ticket, "Use ISO dates.")
    text = draw(app, TicketView(project, ticket.id))
    for words in ("Add due dates", "Each todo gets a date.",
                  "Design document", "Summary is empty"):
        assert words in text, words
    app.views.pop()
    text = draw(app, TicketView(project, ticket.id), keys=[curses.KEY_END])
    for words in ("Keep it simple.", "Use ISO dates.", "History"):
        assert words in text, words


def test_the_screen_of_the_logs(app, ws, tmp_path):
    project = project_with_board(app)
    ticket = ticket_in(project, model.BACKLOG)
    log = tmp_path / "run.log"
    log.write_text("# started\nhello from the agent\n")
    text = draw(app, LogView(project))
    assert "Ticket created by you" in text
    text = draw(app, RunLogView(project, ticket.id, str(log), "the run"))
    assert "hello from the agent" in text
    assert "the run" in text


def test_a_terminal_too_small(app):
    def run(stdscr):
        app.stdscr = stdscr
        app.draw()
        return screen_text(stdscr)
    assert "too small" in with_curses_screen(8, 30, run)


def test_the_loop_runs_until_quit(app, monkeypatch):
    def run(stdscr):
        app.stdscr = stdscr
        script = ScriptedDialogs(monkeypatch, confirm=[True])
        keys = iter([-1, curses.KEY_RESIZE, curses.KEY_F10])
        monkeypatch.setattr(app_module, "read_key", lambda win: next(keys))
        app.run()
        return script
    with_curses_screen(30, 100, run)
    assert not app.running


# ---------------------------------------------------------------------------
# Starting up
# ---------------------------------------------------------------------------

def test_main_version(capsys):
    with pytest.raises(SystemExit):
        main(["--version"])
    assert "yardarm" in capsys.readouterr().out


def test_main_refuses_a_second_copy(ws, capsys):
    assert main(["--root", ws.root]) == 1
    assert "already running" in capsys.readouterr().err


def test_main_refuses_an_unknown_agent(tmp_path):
    with pytest.raises(SystemExit):
        main(["--root", str(tmp_path), "--agent", "nobody"])


def test_main_starts_and_stops(tmp_path, monkeypatch):
    seen = {}

    def wrapper(fn, workspace, engine, settings, notes):
        seen["root"] = workspace.root
        seen["agent"] = settings.agent

    monkeypatch.setattr(curses, "wrapper", wrapper)
    root = tmp_path / "projects"
    assert main(["--root", str(root), "--agent", "claude"]) == 0
    assert seen == {"root": str(root), "agent": "claude"}
    # The lock was given back.
    assert main(["--root", str(root)]) == 0


def test_a_manual_is_started_checked_and_built(app, monkeypatch):
    from yardarm import manual
    project = project_with_board(app)
    scripted = ScriptedDialogs(monkeypatch, menu=[1], prompt=["Martin"])
    app.act("manual_start")
    menu = next(entry for entry in scripted.seen if entry[0] == "menu")
    assert any("Rack room" in label for label in menu[2])
    assert any("Describe the look" in label for label in menu[2])
    assert manual.load_motif(project.manual_dir).key == "rack-room"
    assert manual.load_book(project.manual_dir)["author"] == "Martin"
    assert any(t.is_docs for t in project.tickets.values())
    scripted = ScriptedDialogs(monkeypatch, confirm=[True])
    app.act("manual_check")
    assert "no chapters" in scripted.seen[-1][2]
    opened = []
    monkeypatch.setattr(app, "open_path", opened.append)
    app.act("manual_build")
    built = os.path.join(project.builds_dir, f"{project.slug}-manual.html")
    assert os.path.exists(built)
    assert built in scripted.seen[-1][2] and "Open it now?" in \
        scripted.seen[-1][2]
    assert opened == [built]


def test_choosing_a_suggested_motif_with_no_manual_starts_one(
        app, monkeypatch):
    import json
    from dataclasses import replace
    from yardarm import manual
    project = project_with_board(app)
    slate = replace(manual.MOTIFS[0], key="slate", name="Schoolroom Slate",
                    source="suggested")
    with open(project.motifs_file, "w", encoding="utf-8") as handle:
        json.dump({"motifs": [slate.to_dict()]}, handle)
    # Esc on the list, No, and Esc at the author each start nothing.
    for answers in ({"menu": [None]}, {"menu": [0], "confirm": [False]},
                    {"menu": [0], "confirm": [True], "prompt": [None]}):
        scripted = ScriptedDialogs(monkeypatch, **answers)
        app.act("manual_motif")
        assert not app.engine.has_manual(project)
        assert not project.tickets
        assert "Schoolroom Slate (suggested)" in scripted.seen[0][2][0]
    # Yes, and an author: the manual starts in that motif.
    scripted = ScriptedDialogs(monkeypatch, menu=[0], confirm=[True],
                               prompt=["Martin"])
    app.act("manual_motif")
    assert "no manual yet" in scripted.seen[1][2]
    assert manual.load_motif(project.manual_dir).name == "Schoolroom Slate"
    assert any(t.is_docs for t in project.tickets.values())
    # With a manual, it changes the motif and asks nothing more.
    ScriptedDialogs(monkeypatch, menu=[2])
    app.act("manual_motif")
    assert manual.load_motif(project.manual_dir).key == "rack-room"


def test_describing_a_motif_asks_an_agent(app, monkeypatch):
    project = project_with_board(app)
    calls = []
    monkeypatch.setattr(app.engine, "suggest_motifs",
                        lambda p, wishes="": calls.append(wishes) or True)
    labels = len(app.engine.suggested_motifs(project)) + 5
    ScriptedDialogs(monkeypatch, menu=[labels + 1], prompt=["old maps"])
    app.act("manual_start")
    assert calls == ["old maps"]
    assert not app.engine.has_manual(project)


def test_w_opens_a_file_with_its_app(app, monkeypatch, tmp_path):
    project = project_with_board(app)
    docs = os.path.join(project.workspace_dir, "docs")
    os.makedirs(docs)
    for name in ("guide.pdf", "notes.txt", "code.py"):
        open(os.path.join(docs, name), "w").close()
    os.makedirs(os.path.join(project.workspace_dir, ".git", "x"))
    open(os.path.join(project.workspace_dir, ".git", "x", "hidden.pdf"),
         "w").close()
    launched = []

    class FakePopen:
        def __init__(self, argv, **kwargs):
            launched.append((argv, kwargs.get("start_new_session")))

    monkeypatch.setattr(app_module.subprocess, "Popen", FakePopen)
    app.settings.opener = "my-viewer --new"
    scripted = ScriptedDialogs(monkeypatch, menu=[0])
    app.handle_key(ord("W"))
    menu = scripted.seen[0]
    # The conventions files every project has are offered too.
    assert sorted(menu[2]) == ["AGENTS.md", "CLAUDE.md", "docs/guide.pdf",
                               "docs/notes.txt"]
    assert menu[2][0].startswith("docs/")             # newest first
    assert "my-viewer --new" in menu[3]
    argv, detached = launched[0]
    assert argv[:2] == ["my-viewer", "--new"] and detached
    assert argv[2].endswith(menu[2][0])


def test_the_opener_defaults_to_the_system_one(app, monkeypatch):
    monkeypatch.delenv("YARDARM_OPENER", raising=False)
    app.settings.opener = ""
    monkeypatch.setattr(app_module.sys, "platform", "linux")
    assert app.opener() == ["xdg-open"]
    monkeypatch.setattr(app_module.sys, "platform", "darwin")
    assert app.opener() == ["open"]
# ---------------------------------------------------------------------------
# Running the project, and the shell
# ---------------------------------------------------------------------------

@pytest.fixture
def no_screen(monkeypatch):
    """The terminal calls around a program run outside the screen."""
    for name in ("def_prog_mode", "endwin", "reset_prog_mode", "curs_set"):
        monkeypatch.setattr(curses, name, lambda *a: None)
    waited = []
    monkeypatch.setattr(App, "wait_for_enter",
                        staticmethod(lambda: waited.append(True)))
    return waited


def test_the_shell_opens_in_the_workspace(app, monkeypatch, tmp_path,
                                          no_screen):
    project = project_with_board(app)
    out = tmp_path / "shell.txt"
    shell = tmp_path / "fake-shell"
    shell.write_text(f'#!/bin/sh\npwd -P > "{out}"\n'
                     f'echo "$YARDARM_PROJECT" >> "{out}"\n')
    shell.chmod(0o755)
    monkeypatch.setenv("SHELL", str(shell))
    app.act("shell")
    where, named = out.read_text().split("\n")[:2]
    assert where == os.path.realpath(project.workspace_dir)
    assert named == project.path
    assert "Back from the shell" in app.message
    assert not no_screen                       # a shell does not pause
    monkeypatch.setenv("SHELL", str(tmp_path / "no-such-shell"))
    scripted = ScriptedDialogs(monkeypatch)
    app.act("shell")
    assert scripted.messages()[0][1] == "Shell"


def test_the_shell_on_a_ticket_opens_its_own_work(app, monkeypatch,
                                                 tmp_path, no_screen):
    """On a ticket that is not Done, ! opens the shell in its worktree,
    where its work is until it is merged; on a Done ticket, or away from
    the tickets, in the workspace."""
    project = project_with_board(app)
    ticket = ticket_in(project, model.REVIEW, "Todo list")
    tree = project.worktree_dir(ticket.id)
    os.makedirs(tree)
    out = tmp_path / "shell.txt"
    shell = tmp_path / "fake-shell"
    shell.write_text(f'#!/bin/sh\npwd -P > "{out}"\n'
                     f'echo "$YARDARM_WORKSPACE" >> "{out}"\n')
    shell.chmod(0o755)
    monkeypatch.setenv("SHELL", str(shell))
    app.view.select(ticket.id)
    assert app.shell_directory(project) == (
        tree, f"{ticket.id}'s own work (Review, not Done yet)", tree)
    key(app, "!")
    assert out.read_text().split("\n")[:2] == [os.path.realpath(tree), tree]
    assert f"Back from the shell in {tree}" in app.message
    # Done, its work is in the workspace.
    with app.ws.lock:
        project.move(ticket, model.DONE, model.AUTHOR_HUMAN)
    key(app, "!")
    assert out.read_text().split("\n")[:2] == [
        os.path.realpath(project.workspace_dir), project.workspace_dir]
    # A ticket with no worktree (git off, or not started) has none to open.
    other = ticket_in(project, model.IN_PROCESS, "Not started")
    app.view.select(other.id)
    assert app.shell_directory(project)[0] == project.workspace_dir


def test_the_ticket_menu_opens_a_shell_in_the_tickets_files(
        app, monkeypatch, tmp_path, no_screen):
    """DB-053."""
    project = project_with_board(app)
    ticket = ticket_in(project, model.REVIEW, "Todo list")
    tree = project.worktree_dir(ticket.id)
    os.makedirs(tree)
    out = tmp_path / "shell.txt"
    shell = tmp_path / "fake-shell"
    shell.write_text(f'#!/bin/sh\npwd -P > "{out}"\n')
    shell.chmod(0o755)
    monkeypatch.setenv("SHELL", str(shell))
    banners = []
    real = app.outside

    def outside(argv, **kwargs):
        banners.append(kwargs.get("banner", ""))
        return real(argv, **kwargs)

    monkeypatch.setattr(app, "outside", outside)
    app.view.select(ticket.id)
    at = [m["name"] for m in app.menus()].index("ticket")
    [item] = [i for i in app._menu_items(at)
              if i.get("name") == "ticket_shell"]
    assert item["label"] == "~S~hell in its files"
    assert not item.get("disabled")
    app.act("ticket_shell")
    assert out.read_text().strip() == os.path.realpath(tree)
    assert f"{ticket.id}'s own work (Review, not Done yet)" in banners[-1]
    # Done and merged, or not built yet: the workspace, and why.
    with app.ws.lock:
        project.move(ticket, model.DONE, model.AUTHOR_HUMAN)
    app.view.select(ticket.id)
    assert app.ticket() is ticket
    app.act("ticket_shell")
    assert out.read_text().strip() == os.path.realpath(project.workspace_dir)
    assert f"{ticket.id} has no files of its own (it is Done, and its " \
        "work is merged here)" in banners[-1]
    other = ticket_in(project, model.BACKLOG, "Not started")
    app.view.select(other.id)
    app.act("ticket_shell")
    assert "nothing has been built for it yet" in banners[-1]
    # Cancelled: its worktree is kept, and opened (DB-062).
    with app.ws.lock:
        project.move(other, model.CANCELLED, model.AUTHOR_HUMAN)
    app.view.select(other.id)
    kept = project.worktree_dir(other.id)
    os.makedirs(kept)
    app.act("ticket_shell")
    assert out.read_text().strip() == os.path.realpath(kept)
    assert f"{other.id}'s own work, kept when it was cancelled" in banners[-1]
    os.rmdir(kept)
    app.act("ticket_shell")
    assert "it was cancelled, and nothing of it was kept" in banners[-1]
    # With no ticket selected there is nothing to open.
    app.views.pop()
    app.act("ticket_shell")
    assert app.message == "No ticket here: choose one on the board."


@pytest.mark.skipif(shutil.which("git") is None,
                    reason="git is not installed")
def test_a_cancelled_tickets_branches_are_named(app):
    """DB-062: with its worktree gone."""
    from yardarm import branches
    from yardarm.app import App
    with app.ws.lock:
        project = app.ws.create_project("Gitty", git=True)
    repo, ticket = project.workspace_dir, project.new_ticket("One")
    tree = project.worktree_dir(ticket.id)
    assert branches.open_worktree(repo, tree, ticket.id)[0]
    said = App._cancelled_work(project, ticket.id)
    assert said == "it was cancelled, and nothing of it was kept"
    with open(os.path.join(tree, "a.py"), "w") as handle:
        handle.write("a\n")
    branches.commit_ticket(tree, "one")
    own = branches.branch_name(ticket.id)
    assert App._cancelled_work(project, ticket.id) == \
        f"it was cancelled; its work is on the branch {own}"
    with open(os.path.join(tree, "b.py"), "w") as handle:
        handle.write("b\n")
    kept, error = branches._keep_uncommitted(repo, tree, ticket.id)
    assert kept and not error
    assert App._cancelled_work(project, ticket.id).endswith(
        f"branches {kept} and {own}")


def test_run_uses_the_agents_command(app, monkeypatch, no_screen):
    project = project_with_board(app)
    project.set_run_command("pwd -P > ran.txt; exit 3", "TA-001")
    scripted = ScriptedDialogs(monkeypatch, menu=[0])
    key(app, "x")
    assert "pwd -P > ran.txt" in scripted.seen[0][3]
    assert "TA-001" in scripted.seen[0][3]
    ran = os.path.join(project.workspace_dir, "ran.txt")
    with open(ran, encoding="utf-8") as handle:
        assert handle.read().strip() == os.path.realpath(
            project.workspace_dir)
    assert no_screen == [True]                 # waited for Enter
    assert "exit status 3" in app.message
    assert "Ran pwd -P" in project.log_snapshot()[-1].text
    ScriptedDialogs(monkeypatch, menu=[None])
    key(app, "x")
    assert no_screen == [True]                 # Esc ran nothing


def test_run_on_a_ticket_not_done_runs_its_own_work(app, monkeypatch,
                                                     no_screen):
    """A ticket's work stays in its own worktree until it is Done: x on it
    runs there, and W runs the workspace instead."""
    project = project_with_board(app)
    ticket = ticket_in(project, model.REVIEW, "Todo list")
    tree = project.worktree_dir(ticket.id)
    os.makedirs(tree)
    project.set_run_command('pwd -P > ran.txt; echo "$YARDARM_WORKSPACE" '
                            '>> ran.txt', ticket.id)
    app.view.select(ticket.id)
    assert app.ticket() is ticket
    scripted = ScriptedDialogs(monkeypatch, menu=[0])
    key(app, "x")
    _kind, _title, options, text = scripted.seen[0]
    assert f"Runs in {tree}" in text
    assert f"{ticket.id}'s own work (Review, not Done yet)" in text
    assert options == ["Run it",
                       "Run the workspace instead (what is Done)",
                       "Change the command...",
                       "Ask the agent how to start it"]
    with open(os.path.join(tree, "ran.txt"), encoding="utf-8") as handle:
        assert handle.read().split() == [os.path.realpath(tree), tree]
    assert not os.path.exists(os.path.join(project.workspace_dir, "ran.txt"))
    # The workspace instead: what is Done.
    ScriptedDialogs(monkeypatch, menu=[1])
    key(app, "x")
    ran = os.path.join(project.workspace_dir, "ran.txt")
    with open(ran, encoding="utf-8") as handle:
        assert handle.read().split() == [
            os.path.realpath(project.workspace_dir), project.workspace_dir]
    # Change the command and ask the agent are still where their keys say.
    ScriptedDialogs(monkeypatch, menu=[2], prompt=[None])
    key(app, "x")
    assert project.run_override == ""


def test_run_follows_the_ticket_that_said_how(app, monkeypatch, no_screen):
    """Away from the ticket -- the projects list -- x runs the work of the
    ticket whose run gave the command while it is not Done, and the
    workspace once it is; a guess looks where the command will run."""
    project = project_with_board(app)
    ticket = ticket_in(project, model.REVIEW, "Todo list")
    tree = project.worktree_dir(ticket.id)
    os.makedirs(tree)
    with open(os.path.join(tree, "run.sh"), "w") as handle:
        handle.write("pwd -P > ran.txt\n")
    project.run_from = ticket.id                 # said by its run, then
    app.views.pop()                              # back to the projects list
    assert app.ticket() is None
    # No command known: the guess finds run.sh in the ticket's worktree.
    scripted = ScriptedDialogs(monkeypatch, menu=[0])
    key(app, "x")
    assert "run.sh" in scripted.seen[0][3]
    assert f"Runs in {tree}" in scripted.seen[0][3]
    assert os.path.exists(os.path.join(tree, "ran.txt"))
    # Once the ticket is Done its work is the workspace's.
    project.move(ticket, model.DONE, model.AUTHOR_SYSTEM)
    project.set_run_command("pwd -P > ran.txt", ticket.id)
    scripted = ScriptedDialogs(monkeypatch, menu=[0])
    key(app, "x")
    assert scripted.seen[0][2] == ["Run it", "Change the command...",
                                   "Ask the agent how to start it"]
    assert f"Runs in {project.workspace_dir}" in scripted.seen[0][3]
    assert os.path.exists(os.path.join(project.workspace_dir, "ran.txt"))


def test_ctrl_c_reaches_the_program_not_yardarm(app, monkeypatch,
                                                  no_screen):
    import signal
    project = project_with_board(app)
    before = signal.getsignal(signal.SIGINT)
    project.set_run_override('kill -INT "$PPID"; echo survived > alive.txt')
    ScriptedDialogs(monkeypatch, menu=[0])
    key(app, "x")
    assert os.path.exists(os.path.join(project.workspace_dir, "alive.txt"))
    assert signal.getsignal(signal.SIGINT) is before


def test_run_guesses_or_asks_the_agent(app, monkeypatch, engine, script,
                                       no_screen):
    project = project_with_board(app)
    # Nothing to go on: ask the agent.
    ScriptedDialogs(monkeypatch, menu=[0])
    key(app, "x")
    assert "Asking stub" in app.message
    from test_engine import settle
    settle(engine)
    assert project.run_command == "python3 main.py"
    # Asked again from the run dialog, while one is already going.
    script.add("launch", {"final": "YARDARM-RUN: python3 main.py",
                          "sleep": 2})
    ScriptedDialogs(monkeypatch, menu=[2])
    key(app, "x")
    assert engine.launching(project)
    ScriptedDialogs(monkeypatch, menu=[2])
    key(app, "x")
    assert "already" in app.message
    settle(engine)
    # A guess from the files, when the agent has not said.
    project.run_command = ""
    with open(os.path.join(project.workspace_dir, "run.sh"), "w") as handle:
        handle.write("echo guessed > guessed.txt\n")
    scripted = ScriptedDialogs(monkeypatch, menu=[0])
    key(app, "x")
    assert "run.sh" in scripted.seen[0][3]
    assert os.path.exists(os.path.join(project.workspace_dir, "guessed.txt"))


def test_run_with_nothing_known_while_the_agent_looks(app, monkeypatch,
                                                      engine, script):
    project = project_with_board(app)
    script.add("launch", {"final": "YARDARM-RUN: x", "sleep": 2})
    engine.launch(project)
    ScriptedDialogs(monkeypatch)
    key(app, "x")
    assert "still finding" in app.message


def test_the_owners_run_command(app, monkeypatch, no_screen):
    project = project_with_board(app)
    # Nothing known: typing a command from the run dialog.
    ScriptedDialogs(monkeypatch, menu=[1], prompt=["echo mine"])
    key(app, "x")
    assert project.run_override == "echo mine"
    assert "x now runs: echo mine" in app.message
    # Offered back unchanged: nothing changes.
    scripted = ScriptedDialogs(monkeypatch, prompt=[...])
    app.act("run_command")
    assert scripted.seen[0][3] == "echo mine"
    assert project.run_override == "echo mine"
    # The agent's command is named; blank hands the choice back.
    project.set_run_command("make run", "TA-002")
    scripted = ScriptedDialogs(monkeypatch, menu=[1], prompt=[""])
    key(app, "x")
    assert project.run_override == ""
    assert "Your command is cleared" in app.message
    ScriptedDialogs(monkeypatch, prompt=[None])
    app.act("run_command")
    assert project.run_override == ""


def test_the_owners_check_command(app, monkeypatch):
    project = project_with_board(app)
    entry = [i for i in app._menu_items(1) if i.get("name") ==
             "check_command"]
    assert entry, "Project > Check command is in the menu"
    scripted = ScriptedDialogs(monkeypatch, prompt=["pytest -q && ruff ."])
    app.act("check_command")
    assert project.check_override == "pytest -q && ruff ."
    assert project.checks == "pytest -q && ruff ."
    assert "After every PASS, yardarm runs: pytest -q && ruff ." \
        in app.message
    assert "join them with &&" in str(scripted.seen[0])
    # The agent's is named, and is what blank goes back to.
    project.check_command = "make check"
    scripted = ScriptedDialogs(monkeypatch, prompt=[""])
    app.act("check_command")
    assert "The agent's: make check" in str(scripted.seen[0])
    assert project.check_override == "" and project.checks == "make check"
    assert "the agent's is used: make check" in app.message
    # Offered back unchanged, or cancelled: nothing changes.
    ScriptedDialogs(monkeypatch, prompt=["make check"])
    app.act("check_command")
    ScriptedDialogs(monkeypatch, prompt=[None])
    app.act("check_command")
    assert project.check_override == ""


# ---------------------------------------------------------------------------
# Holding a ticket, and cancelling one
# ---------------------------------------------------------------------------

def test_h_holds_one_ticket_and_releases_it(app, monkeypatch):
    project = project_with_board(app)
    ticket = ticket_in(project, model.IN_PROCESS, "Add due dates")
    app.views[-1] = BoardView(project)
    ScriptedDialogs(monkeypatch)             # no question: no run going
    key(app, "h")
    assert ticket.held and ticket.column == model.IN_PROCESS
    assert "held" in app.message and "h releases it" in app.message
    entry = [i for i in app._menu_items(2) if i.get("name") == "hold"]
    assert entry and entry[0]["checked"]
    assert project.state == model.PAUSED     # the project is left alone
    key(app, "h")
    assert not ticket.held
    assert "released" in app.message and "s starts it" in app.message
    assert type(project)(project.path).load().tickets[ticket.id].held \
        is False


def test_h_on_a_finished_ticket_has_nothing_to_hold(app, monkeypatch):
    project = project_with_board(app)
    ticket = ticket_in(project, model.DONE, "Finished work")
    app.views[-1] = BoardView(project)
    key(app, "h")
    assert not ticket.held
    assert "nothing to hold" in app.message


def test_x_cancels_a_ticket_once_you_say_yes(app, monkeypatch, settings):
    project = project_with_board(app)
    ticket = ticket_in(project, model.REVIEW, "A wrong idea")
    app.views[-1] = BoardView(project)
    scripted = ScriptedDialogs(monkeypatch, confirm=[False, True])
    key(app, "X")
    assert ticket.column == model.REVIEW               # No changes nothing
    assert "nothing of it is merged" in str(scripted.seen[0])
    assert "m moves it back" in str(scripted.seen[0])
    key(app, "X")
    assert ticket.column == model.CANCELLED
    assert "cancelled" in app.message
    # The cursor follows it into the Done lane, where it is drawn last.
    assert app.ticket() is ticket
    entry = [i for i in app._menu_items(2) if i.get("name") == "cancel"]
    assert entry and entry[0].get("disabled")
    key(app, "X")
    assert "already cancelled" in app.message
    assert len(scripted.seen) == 2


def test_a_cancelled_ticket_on_the_board_and_back(app, monkeypatch):
    project = project_with_board(app)
    ticket_in(project, model.DONE, "Finished work")
    gone = ticket_in(project, model.CANCELLED, "Dropped idea")
    held = ticket_in(project, model.BACKLOG, "Waiting idea", held=True)
    app.views[-1] = BoardView(project)
    text = draw(app)
    assert "Done 1 ×1" in text
    assert f"{gone.id}× cancelled" in text and "Dropped idea" in text
    assert f"{held.id}‖" in text and "held" in text
    board = app.views[-1]
    board.select(gone.id)
    assert board.column == model.DONE and app.ticket() is gone
    text = draw(app)
    assert "Cancelled: never worked on, nothing merged" in text
    # m lists Cancelled, and moves the ticket back out of it.
    scripted = ScriptedDialogs(monkeypatch, menu=[0])
    key(app, "m")
    assert scripted.seen[0][2][-1].startswith("Cancelled")
    assert gone.column == model.BACKLOG
    assert held.held


def test_the_ticket_page_says_held_and_cancelled(app, ws):
    project = project_with_board(app)
    held = ticket_in(project, model.TESTING, "Held one", held=True)
    gone = ticket_in(project, model.CANCELLED, "Gone one")
    assert "h releases it" in draw(app, TicketView(project, held.id))
    app.views.pop()
    text = draw(app, TicketView(project, gone.id))
    assert "cancelled: never worked on" in text and "Cancelled" in text


# ---------------------------------------------------------------------------
# Archiving a project (DB-028)
# ---------------------------------------------------------------------------

def test_archiving_hides_a_project_and_H_shows_it_again(app, monkeypatch):
    with app.ws.lock:
        keep = app.ws.create_project("Alpha", git=False)
        hide = app.ws.create_project("Beta", git=False)
    projects = app.views[0]
    projects.select(app, hide)
    # Asked first; No keeps it.
    scripted = ScriptedDialogs(monkeypatch, confirm=[False, True])
    key(app, "a")
    assert not hide.archived
    assert "Nothing is deleted" in str(scripted.seen[0])
    key(app, "a")
    assert hide.archived
    assert "Beta is archived" in app.message
    assert projects.projects(app) == [keep]
    with app.ws.lock:
        assert Project(hide.path).load().archived     # kept on disk
    assert os.path.isdir(hide.path)                    # nothing deleted
    # H lists every project, archived ones too; a brings one back.
    key(app, "H")
    assert app.show_archived
    assert projects.projects(app) == [keep, hide]
    assert "Archived projects shown (1)" in app.message
    view_menu = [m["name"] for m in app.menus()].index("view")
    entry = [i for i in app._menu_items(view_menu) if i.get("name") ==
             "show_archived"]
    assert entry and entry[0]["checked"]
    projects.select(app, hide)
    ScriptedDialogs(monkeypatch)                       # no question
    key(app, "a")
    assert not hide.archived
    assert "back on the projects screen" in app.message
    key(app, "H")
    assert not app.show_archived
    assert projects.projects(app) == [keep, hide]


def test_archiving_from_its_board_goes_back_to_the_projects(app,
                                                           monkeypatch):
    project = project_with_board(app)
    project.state = model.RUNNING
    scripted = ScriptedDialogs(monkeypatch, confirm=[True])
    app.act("archive")
    assert "goes on working while it is hidden" in str(scripted.seen[0])
    assert project.archived and project.state == model.RUNNING
    assert len(app.views) == 1
    assert app.project() is None
    entry = [i for i in app._menu_items(1) if i.get("name") == "archive"]
    assert entry and entry[0].get("disabled")


def test_code_review_can_be_turned_off_for_a_project(app, settings):
    project = project_with_board(app)
    settings.review = True
    entry = [i for i in app._menu_items(1) if i.get("name") ==
             "code_review"]
    assert entry and entry[0]["checked"]
    app.act("code_review")
    assert project.review is False
    assert "code review off" in app.message
    entry = [i for i in app._menu_items(1) if i.get("name") ==
             "code_review"]
    assert not entry[0]["checked"]
    app.act("code_review")
    assert project.review is None          # follows the settings again
    assert "code review on" in app.message


# -- the Gemini agent (DB-037) -------------------------------------------------
def test_gemini_asks_for_the_key_first_and_sets_up(app, monkeypatch):
    from yardarm import config, gemini
    project_with_board(app)
    listed = []

    def models(key):
        listed.append(key)
        return ["gemini-2.5-pro", "gemini-2.5-flash"]

    monkeypatch.setattr(gemini, "models", models)
    monkeypatch.setattr(gemini, "saved_key", lambda: "AIza-saved-wxyz")
    got = []

    def fake_setup(model, key, make_default):
        got.append((model, key, make_default))
        config.write_section("agent:gemini", gemini.profile_lines(model))
        config.save_value("agent", "use", "gemini")
        return gemini.Outcome(model, "ready", True)

    monkeypatch.setattr(gemini, "setup", fake_setup)
    script = ScriptedDialogs(monkeypatch, menu=[0, 1], confirm=[True])
    app.act("gemini")
    app.cloud_setup.join(10)
    assert listed == ["AIza-saved-wxyz"]
    assert got == [("gemini-2.5-flash", "AIza-saved-wxyz", True)]
    key_menu, model_menu = script.seen[0], script.seen[1]
    assert key_menu[1] == "Gemini API key"
    assert key_menu[2][0] == "Use the saved key (ending wxyz)"
    assert model_menu[2] == ["gemini-2.5-pro  (suggested)",
                             "gemini-2.5-flash"]
    assert app.settings.agent == "gemini"
    assert "Google Gemini ready" in app.message


def test_gemini_refused_key_stops_before_the_models(app, monkeypatch):
    from yardarm import gemini
    monkeypatch.setattr(gemini, "saved_key", lambda: "")

    def refused(key):
        assert key == "AIza-typed"
        raise gemini.GeminiError("Google refused the key.")

    monkeypatch.setattr(gemini, "models", refused)
    script = ScriptedDialogs(monkeypatch, menu=[1], prompt=[" AIza-typed "])
    secret = []
    real = script._prompt

    def spy(stdscr, title, label, default="", notes=None, **kw):
        secret.append(kw.get("secret"))
        return real(stdscr, title, label, default, notes)

    from yardarm import dialogs
    monkeypatch.setattr(dialogs, "prompt", spy)
    app.act("gemini")
    assert secret == [True]                  # typed, it is not shown
    assert app.cloud_setup is None
    assert script.seen[-1][0] == "message"
    assert "refused the key" in script.seen[-1][2]
    # Going back from the key asks nothing more.
    ScriptedDialogs(monkeypatch, menu=[None])
    app.act("gemini")
    assert app.cloud_setup is None


# -- the Antigravity CLI agent (DB-038) -----------------------------------------
def test_agy_checks_the_sign_in_then_sets_up(app, monkeypatch):
    from yardarm import agy, config
    project_with_board(app)
    monkeypatch.setattr(agy, "check_signed_in", lambda: None)
    monkeypatch.setattr(agy, "models",
                        lambda: ["gemini-3.1-pro", "gemini-3-flash"])
    got = []

    def fake_setup(model, make_default):
        got.append((model, make_default))
        config.write_section("agent:agy", agy.profile_lines(model))
        config.save_value("agent", "use", "agy")
        return agy.Outcome(model, "ready", True)

    monkeypatch.setattr(agy, "setup", fake_setup)
    script = ScriptedDialogs(monkeypatch, menu=[2], confirm=[True])
    app.act("agy")
    app.cloud_setup.join(10)
    assert script.seen[0][2] == ["agy's own choice of model",
                                 "gemini-3.1-pro", "gemini-3-flash"]
    assert got == [("gemini-3-flash", True)]
    assert app.settings.agent == "agy"
    assert "Antigravity ready" in app.message
    # agy's own choice: no model named.
    ScriptedDialogs(monkeypatch, menu=[0], confirm=[False])
    app.act("agy")
    app.cloud_setup.join(10)
    assert got[-1] == ("", False)


def test_agy_signed_out_says_how_and_asks_nothing_more(app, monkeypatch):
    from yardarm import agy

    def signed_out():
        raise agy.AgyError("agy is not signed in. Run `agy login`.")

    monkeypatch.setattr(agy, "check_signed_in", signed_out)
    script = ScriptedDialogs(monkeypatch)
    app.act("agy")
    assert app.cloud_setup is None
    assert script.seen == [("message", "Antigravity",
                            "agy is not signed in. Run `agy login`.", True)]


# -- the Ollama cloud agent (DB-032) ------------------------------------------
def test_ollama_cloud_sets_up_and_reloads_the_settings(app, monkeypatch):
    from yardarm import config, ollamacloud
    project_with_board(app)
    monkeypatch.setattr(ollamacloud, "models",
                        lambda: [ollamacloud.DEFAULT_MODEL, "glm-5.3"])
    monkeypatch.setattr(ollamacloud, "saved_key", lambda: "sk-saved-abcd")
    got = []

    def fake_setup(model, key, make_default):
        got.append((model, key, make_default))
        config.write_section("agent:ollama-cloud",
                             ollamacloud.profile_lines(model))
        config.save_value("agent", "use", "ollama-cloud")
        return ollamacloud.Outcome(model, "ready", True)

    monkeypatch.setattr(ollamacloud, "setup", fake_setup)
    script = ScriptedDialogs(monkeypatch, menu=[1, 0], confirm=[True])
    app.act("ollama_cloud")
    app.cloud_setup.join(10)
    assert got == [("glm-5.3", "sk-saved-abcd", True)]
    key_menu = script.seen[1]
    assert key_menu[2][0] == "Use the saved key (ending abcd)"
    assert app.settings.agent == "ollama-cloud"
    assert "Ollama cloud ready" in app.message


def test_ollama_cloud_typed_key_is_hidden_and_failures_change_nothing(
        app, monkeypatch):
    from yardarm import ollamacloud
    monkeypatch.setattr(ollamacloud, "models", lambda: ["glm-5.3"])
    monkeypatch.setattr(ollamacloud, "saved_key", lambda: "")

    def failing(model, key, make_default):
        assert key == "sk-typed"
        raise ollamacloud.CloudError("Ollama refused the key.")

    monkeypatch.setattr(ollamacloud, "setup", failing)
    script = ScriptedDialogs(monkeypatch, menu=[0, 1],
                             prompt=[" sk-typed "], confirm=[False])
    calls = []
    real = script._prompt

    def spy(stdscr, title, label, default="", notes=None, secret=False):
        calls.append(secret)
        return real(stdscr, title, label, default, notes)

    from yardarm import dialogs
    monkeypatch.setattr(dialogs, "prompt", spy)
    app.act("ollama_cloud")
    app.cloud_setup.join(10)
    assert calls == [True]
    assert app.message == "Ollama cloud: Ollama refused the key. " \
                          "Nothing was changed."
    # An empty clipboard says so and stops.
    monkeypatch.setattr(ollamacloud, "clipboard", lambda: "")
    ScriptedDialogs(monkeypatch, menu=[0, 0])
    app.act("ollama_cloud")


# -- the local model agent (DB-039) -------------------------------------------
def test_local_model_lists_marks_and_sets_up(app, monkeypatch):
    from yardarm import config, localmodel
    from yardarm.localmodel import Model
    project_with_board(app)
    gib = 1024 ** 3
    found = [Model("big:70b", 40 * gib, ["tools"]),
             Model("qwen3:8b", 5 * gib, ["tools"]),
             Model("plain:3b", 2 * gib, ["completion"])]
    monkeypatch.setattr(localmodel, "check_running", lambda: "0.40.25")
    monkeypatch.setattr(localmodel, "models", lambda: found)
    monkeypatch.setattr(localmodel, "memory", lambda: 16 * gib)
    got = []

    def fake_setup(name, make_default):
        got.append((name, make_default))
        copy = localmodel.copy_name(name)
        config.write_section("agent:local", localmodel.profile_lines(
            copy, "http://localhost:11434"))
        config.save_value("agent", "use", "local")
        return localmodel.Outcome(name, copy, "ready", True)

    monkeypatch.setattr(localmodel, "setup", fake_setup)
    script = ScriptedDialogs(monkeypatch, menu=[1], confirm=[True])
    app.act("local_model")
    app.cloud_setup.join(10)
    assert got == [("qwen3:8b", True)]
    _, title, options, text = script.seen[0]
    assert options == ["big:70b  (40 GB, too big for this machine)",
                       "qwen3:8b  (5.0 GB, recommended)",
                       "plain:3b  (2.0 GB, no tool calling)"]
    assert "16 GB of memory" in text
    assert "3 to 5 minutes" in script.seen[1][2]
    assert app.settings.agent == "local"
    assert "Local model ready: yardarm-qwen3-8b" in app.message


def test_local_model_refusals(app, monkeypatch):
    from yardarm import localmodel
    from yardarm.localmodel import LocalError, Model

    def not_running():
        raise LocalError("Ollama is not running at http://localhost:11434.")

    monkeypatch.setattr(localmodel, "check_running", not_running)
    script = ScriptedDialogs(monkeypatch)
    app.act("local_model")
    assert script.seen[0][0] == "message"
    assert "not running" in script.seen[0][2]
    # Running, but nothing pulled.
    monkeypatch.setattr(localmodel, "check_running", lambda: "0.40.25")
    monkeypatch.setattr(localmodel, "models", list)
    script = ScriptedDialogs(monkeypatch)
    app.act("local_model")
    assert "ollama pull" in script.seen[0][2]
    # A model without tool calling is refused before anything runs.
    monkeypatch.setattr(localmodel, "models",
                        lambda: [Model("plain:3b", 1, ["completion"])])
    monkeypatch.setattr(localmodel, "setup", lambda *a, **k: 1 / 0)
    script = ScriptedDialogs(monkeypatch, menu=[0])
    app.act("local_model")
    assert "cannot call tools" in script.seen[1][2]
    assert app.cloud_setup is None
    # The setup's own failure is said, with nothing changed.
    monkeypatch.setattr(localmodel, "models",
                        lambda: [Model("qwen3:8b", 1, ["tools"])])

    def failing(name, make_default):
        raise LocalError("qwen3:8b did not answer.")

    monkeypatch.setattr(localmodel, "setup", failing)
    ScriptedDialogs(monkeypatch, menu=[0], confirm=[False])
    app.act("local_model")
    app.cloud_setup.join(10)
    assert app.message == ("Local model: qwen3:8b did not answer. "
                           "Nothing was changed.")


# -- scrolling a long ticket (DB-034, DB-036) ----------------------------------
def _long_ticket_view(app, total=100, body=10):
    project = project_with_board(app)
    ticket = project.new_ticket("Long")
    view = TicketView(project, ticket.id)
    app.views.append(view)
    view._total, view._body = total, body
    return view


def test_g_and_end_jump_to_the_bottom_and_g_home_to_the_top(app):
    view = _long_ticket_view(app)
    app.handle_key(ord("G"))
    assert view.top == 90
    app.handle_key(ord("g"))
    assert view.top == 0
    app.handle_key(curses.KEY_END)
    assert view.top == 90
    app.handle_key(curses.KEY_HOME)
    assert view.top == 0
    # A short ticket: nowhere to go, and no harm done.
    view._total = 5
    app.handle_key(ord("G"))
    assert view.top == 0
    assert "G bottom" in view.hint(app)
    from yardarm import helptext
    keys = [k for s in helptext.SECTIONS if s.title == "Ticket"
            for k, _ in s.entries]
    assert "G  End" in keys


def test_a_flood_of_scroll_keys_is_over_at_once(app, monkeypatch):
    view = _long_ticket_view(app)
    drawn = []
    monkeypatch.setattr(app, "draw", lambda: drawn.append(1))
    # A trackpad's momentum: far more downs than the ticket has lines, then
    # one up, then a letter.
    app.stdscr = StubScreen(keys=[curses.KEY_DOWN] * 1500
                            + [curses.KEY_UP, ord("x")])
    app.handle_key(app.next_key())
    app.drain_scrolling()
    assert view.top == 89                     # at the bottom, then one up
    assert app.stdscr.keys == []              # nothing left to work through
    assert drawn == []                        # and no drawing in between
    assert app._pending == ord("x")           # the letter is kept, in order
    assert app.next_key() == ord("x")
    assert app._pending is None


def test_the_loop_draws_once_after_a_flood(app, monkeypatch):
    view = _long_ticket_view(app)
    drawn = []
    monkeypatch.setattr(app, "draw", lambda: drawn.append(view.top))
    keys = [curses.KEY_NPAGE] * 300

    class Screen(StubScreen):
        empty = 0

        def get_wch(self):
            if not self.keys:
                # The drain's look ahead finds nothing; the loop's next wait
                # is where the test ends.
                Screen.empty += 1
                if Screen.empty > 1:
                    app.running = False
            return super().get_wch()

    app.stdscr = Screen(keys=keys)
    app.run()
    assert view.top == 90
    assert drawn == [0, 90]                   # before the flood, then after it


def test_design_review_can_be_turned_on_for_a_project(app, settings):
    project = project_with_board(app)
    settings.design_review = False
    entry = [i for i in app._menu_items(1) if i.get("name") ==
             "design_review"]
    assert entry and not entry[0]["checked"]
    app.act("design_review")
    assert project.design_review is True
    assert "design review on" in app.message
    project.design_review = None
    project.save()
    app.act("design_review")
    assert project.design_review is True
    app.act("design_review")
    assert project.design_review is None   # follows the settings again
    assert "design review off" in app.message


def test_retry_now_tries_a_waiting_ticket_at_once(app):
    import time as clock
    project = project_with_board(app)
    ticket = ticket_in(project, model.BACKLOG, "Waits")
    assert app.ticket() is ticket
    app.act("retry_now")
    assert "not waiting to retry" in app.message
    ticket.retry_after = clock.time() + 300
    app.act("retry_now")
    assert ticket.retry_after == 0
    assert "cleared its retry in" in app.message
    assert any(i.get("name") == "retry_now" and i.get("key") == "y"
               for i in app._menu_items(2))
