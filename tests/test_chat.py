# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Martin J. Gallagher
"""Side conversations (DB-041): asking about a run, a ticket, a project or
yardarm, with a stand-in agent."""

from __future__ import annotations

import json
import os
import threading

import pytest

from yardarm import chat, config, dialogs, model
from yardarm.agent import RunResult, Usage
from yardarm.app import App
from yardarm.views import (BoardView, LogView, ProjectsView, RunLogView,
                           TicketView)

from support import StubScreen, script_keys, with_curses_screen


class FakeRun:
    """Records each question; answers with ``answer``, writing a Claude
    Code result event naming ``session`` into the log."""

    calls: list = []
    answer = "It is adding the totals."
    session = "fork-1"
    release: threading.Event | None = None

    def __init__(self, argv, cwd, prompt, log_path, **kwargs):
        self.argv, self.cwd, self.prompt = argv, cwd, prompt
        self.log_path, self.kwargs = log_path, kwargs
        self.cancelled = False
        FakeRun.calls.append(self)

    def run(self):
        if FakeRun.release is not None:
            FakeRun.release.wait(10)
        with open(self.log_path, "w", encoding="utf-8") as handle:
            handle.write(json.dumps({"type": "result",
                                     "session_id": FakeRun.session}) + "\n")
        if self.cancelled:
            return RunResult(cancelled=True)
        return RunResult(exit_code=0, final=FakeRun.answer,
                         usage=Usage(input=100, output=20))

    def cancel(self):
        self.cancelled = True


@pytest.fixture(autouse=True)
def fresh_fake():
    FakeRun.calls = []
    FakeRun.answer = "It is adding the totals."
    FakeRun.session = "fork-1"
    FakeRun.release = None


def _project(ws):
    with ws.lock:
        return ws.create_project("Shop", requirements="Sell hats.\n",
                                 git=False)


def _run(project, tmp_path, session="run-session-7", directory=None,
         outcome="running"):
    """A ticket with one implement run, its log and prompt written."""
    ticket = project.new_ticket("Add totals")
    rel = f"runs/{ticket.id}/01-implement.log"
    path = os.path.join(project.path, rel)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    where = directory if directory is not None else str(tmp_path / "wt")
    os.makedirs(where, exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(f"# started now\n# command: claude -p\n"
                     f"# directory: {where}\n")
        handle.write(json.dumps({"type": "system", "subtype": "init",
                                 "session_id": session,
                                 "model": "m"}) + "\n")
        handle.write("plain line: reading app.py\n")
    with open(path[:-4] + ".prompt.md", "w", encoding="utf-8") as handle:
        handle.write("Implement totals for the basket.\n")
    ticket.runs.append({"n": 1, "stage": "implement", "agent": "claude",
                        "outcome": outcome, "log": rel})
    return ticket, path, where


def _conversation(target, settings, ws, profile=None, cwd=None):
    profile = profile or config.Settings().profile("claude")
    return chat.Conversation(target, settings, ws.root, profile,
                             cwd or ws.root, about=lambda: "THE CONTEXT",
                             runner=FakeRun)


# -- asking ---------------------------------------------------------------------
def test_an_answer_is_kept_and_counted(ws, settings):
    project = _project(ws)
    target = chat.project_target(project)
    convo = _conversation(target, settings, ws,
                          profile=config.Settings().profile("codex"))
    assert convo.ask("  What is stuck?  ")
    convo.wait()
    who = [(m["who"], m["text"]) for m in convo.snapshot()]
    assert who == [("you", "What is stuck?"),
                   ("agent", "It is adding the totals.")]
    asked = FakeRun.calls[0]
    assert "THE CONTEXT" in asked.prompt and "What is stuck?" in asked.prompt
    assert "read-only" in asked.prompt
    assert "--sandbox" in asked.argv and "read-only" in asked.argv
    assert "--resume" not in asked.argv
    assert project.usage().tokens == 120
    # Kept on disk: opened again, it is all there, and the next question
    # carries the conversation so far.
    again = _conversation(target, settings, ws,
                          profile=config.Settings().profile("codex"))
    assert [m["text"] for m in again.snapshot()] == \
        ["What is stuck?", "It is adding the totals."]
    again.ask("And then?")
    again.wait()
    assert "Owner: What is stuck?" in FakeRun.calls[1].prompt
    assert "You: It is adding the totals." in FakeRun.calls[1].prompt


def test_a_claude_run_is_asked_through_a_fork_of_its_own_session(
        ws, settings, tmp_path):
    project = _project(ws)
    ticket, log, where = _run(project, tmp_path)
    target = chat.run_target(project, ticket.id, log, "run #1")
    assert target.run["stage"] == "implement"
    convo = _conversation(target, settings, ws)
    convo.ask("Why did you change app.py?")
    convo.wait()
    first = FakeRun.calls[0]
    at = first.argv.index("--resume")
    assert first.argv[at:at + 3] == ["--resume", "run-session-7",
                                     "--fork-session"]
    assert first.cwd == where                 # where the session lives
    assert first.prompt.endswith("Why did you change app.py?")
    assert "copy of that run" in first.prompt
    assert "--permission-mode" in first.argv and "dontAsk" in first.argv
    # Later questions continue the copy, not the run.
    assert convo.session == "fork-1"
    convo.ask("And the tests?")
    convo.wait()
    second = FakeRun.calls[1]
    at = second.argv.index("--resume")
    assert second.argv[at:at + 2] == ["--resume", "fork-1"]
    assert "--fork-session" not in second.argv
    # The copy is remembered across a restart.
    assert _conversation(target, settings, ws).session == "fork-1"


def test_without_a_session_the_run_is_described_instead(ws, settings,
                                                        tmp_path):
    project = _project(ws)
    ticket, log, where = _run(project, tmp_path)
    os.rmdir(where)                           # its worktree is gone
    target = chat.run_target(project, ticket.id, log, "run #1")
    convo = chat.Conversation(
        target, settings, ws.root, config.Settings().profile("claude"),
        ws.root, about=lambda: chat.context(
            target, ws, {(project.slug, ticket.id)}), runner=FakeRun)
    convo.ask("What is it doing?")
    convo.wait()
    asked = FakeRun.calls[0]
    assert "--resume" not in asked.argv
    assert "still running" in asked.prompt
    assert "Implement totals for the basket." in asked.prompt
    assert "reading app.py" in asked.prompt
    assert "session started (m)" in asked.prompt   # the JSON made readable


def test_failures_busy_and_stopping(ws, settings):
    project = _project(ws)
    convo = _conversation(chat.project_target(project), settings, ws)
    FakeRun.answer = ""
    convo.ask("Anything?")
    convo.wait()
    assert convo.snapshot()[-1]["who"] == "yardarm"
    assert convo.snapshot()[-1]["text"].startswith("No answer:")
    # One question at a time; an empty one is not asked.
    FakeRun.answer = "Yes."
    FakeRun.release = threading.Event()
    assert convo.ask("First")
    assert convo.busy
    assert not convo.ask("Second")
    assert not convo.ask("   ")
    convo.stop()
    FakeRun.release.set()
    convo.wait()
    assert convo.snapshot()[-1]["text"] == "No answer: stopped."


# -- what each is about ----------------------------------------------------------
def test_the_context_follows_the_target(ws, settings, tmp_path):
    project = _project(ws)
    ticket, log, _ = _run(project, tmp_path, outcome="pass")
    project.comment(ticket, model.AUTHOR_AGENT, "Tests failed: off by one",
                    stage=model.STAGE_TEST)
    run = chat.context(chat.run_target(project, ticket.id, log, "r"), ws)
    assert "ended: pass" in run and "Add totals" in run
    tick = chat.context(chat.ticket_target(project, ticket.id), ws)
    assert "Tests failed: off by one" in tick and "Agent runs" in tick
    proj = chat.context(chat.project_target(project), ws)
    assert "Sell hats." in proj and f"{ticket.id} Add totals" in proj
    app = chat.context(chat.app_target(ws.root), ws)
    assert "Project Shop" in app and "Agent runs going: 0" in app
    assert chat.context(chat.app_target(ws.root), None) == \
        "yardarm has no projects yet."
    # Where each conversation is kept.
    assert chat.run_target(project, ticket.id, log, "r").path == \
        log[:-4] + ".chat.jsonl"
    assert chat.app_target(ws.root).path == os.path.join(ws.root,
                                                         ".chat.jsonl")


# -- the screen ------------------------------------------------------------------
def test_the_app_asks_about_what_is_on_the_screen(ws, engine, settings,
                                                  tmp_path, monkeypatch):
    app = App(StubScreen(), ws, engine, settings)
    project = _project(ws)
    ticket, log, _ = _run(project, tmp_path)
    opened = []
    monkeypatch.setattr(dialogs, "chat", lambda stdscr, title, convo, intro:
                        opened.append((title, convo, intro)))
    cases = [(ProjectsView(), chat.KIND_APP),
             (BoardView(project), chat.KIND_PROJECT),
             (LogView(project), chat.KIND_PROJECT),
             (LogView(project, ticket.id), chat.KIND_TICKET),
             (TicketView(project, ticket.id), chat.KIND_TICKET),
             (RunLogView(project, ticket.id, log, "run #1"), chat.KIND_RUN)]
    for view, kind in cases:
        app.views = [ProjectsView()] if isinstance(view, ProjectsView) \
            else [ProjectsView(), view]
        assert app.chat_target().kind == kind, view.name
    app.act("ask")
    title, convo, intro = opened[-1]
    assert title.startswith("Ask") and "run #1" in title
    assert "copy of the run's own Claude Code session" in intro
    # The same conversation comes back, so an answer still coming is kept.
    app.handle_key(ord("i"))
    assert opened[-1][1] is convo


class FakeConversation:
    def __init__(self):
        self.asked: list = []
        self.busy = False
        self.messages = [{"who": "you", "text": "Why?", "time": 0},
                         {"who": "agent", "agent": "claude",
                          "text": "Because ✅ " + "the totals " * 30,
                          "time": 0}]

    def snapshot(self):
        return list(self.messages)

    def ask(self, text):
        self.asked.append(text)
        return True

    def stop(self):
        pass


def test_the_chat_box_takes_a_question_and_shows_the_answer(monkeypatch):
    convo = FakeConversation()
    script_keys(monkeypatch, ["h", "i", "?", 10, 27])
    with_curses_screen(30, 100, lambda s: dialogs.chat(s, "Ask", convo,
                                                       "intro"))
    assert convo.asked == ["hi?"]
    rows = dialogs._chat_rows(convo.snapshot(), 40, "intro")
    assert rows[0][0][1] == "You" and rows[3][0][1] == "claude"
    from yardarm import theme
    assert all(theme.cells(seg[1]) <= 40 - seg[0] for row in rows
               for seg in row)
    # With nothing said yet, the box explains itself.
    assert dialogs._chat_rows([], 40, "Ask this run anything.")[0][0][1] \
        == "Ask this run anything."
