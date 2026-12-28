# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Martin J. Gallagher
"""The scorecard of models (DB-059): what counts, what it suggests, and its
screen."""

from __future__ import annotations

import json

import pytest

from yardarm import config, model, scorecard
from yardarm.app import App
from yardarm.config import AgentProfile
from yardarm.model import Ticket
from yardarm.views import ScorecardView, scorecard_document

from support import ScriptedDialogs, StubScreen, screen_text, \
    with_curses_screen
from test_engine import drive, make, settle, started

BUILD, TEST, REVIEW = (model.STAGE_IMPLEMENT, model.STAGE_TEST,
                       model.STAGE_REVIEW)
DESIGN, LOOK = model.STAGE_DESIGN, model.STAGE_DESIGN_REVIEW


class Story:
    """A ticket whose runs, checks and moves happen one after another."""

    def __init__(self, complexity="simple", agent="claude", name="sonnet"):
        self.ticket = Ticket(id="T-1", title="t", complexity=complexity,
                             column=model.IN_PROCESS)
        self.agent, self.name, self.at = agent, name, 100.0

    def run(self, stage, outcome, used=0, name=None, **more):
        run = {"n": len(self.ticket.runs) + 1, "stage": stage,
               "agent": self.agent, "started": self.at,
               "ended": self.at + 5, "outcome": outcome, **more}
        name = self.name if name is None else name
        if name:
            run["model"] = name
        if used:
            run["usage"] = {"in": used, "out": 0, "total": used}
        self.ticket.runs.append(run)
        self.at += 5
        return self

    def check(self, outcome, **more):
        self.ticket.checks.append({"time": self.at, "outcome": outcome,
                                   **more})
        return self

    def move(self, to, who=model.AUTHOR_SYSTEM, why=""):
        self.ticket.history.append({"time": self.at, "actor": who,
                                    "from": self.ticket.column, "to": to,
                                    "why": why})
        self.ticket.column = to
        self.at += 1
        return self

    def built(self, **more):
        return self.run(BUILD, "done", **more).move(model.TESTING)

    def passes(self):
        return self.run(TEST, "passed").move(model.REVIEW)


def row(tickets, stage=BUILD, name="sonnet", complexity="simple"):
    found = [r for r in scorecard.rows([t.ticket for t in tickets])
             if (r.stage, r.model, r.complexity) == (stage, name, complexity)]
    assert len(found) == 1, found
    return found[0]


def score(story, stage=BUILD, name="sonnet"):
    got = row([story], stage, name)
    return got.passed, got.judged


# -- a build's first pass ------------------------------------------------------
def test_a_build_that_reaches_review_passed():
    assert score(Story().built().passes()) == (1, 1)
    assert score(Story().built().run(TEST, "passed").check("passed")
                 .check("passed", kind="start").run(REVIEW, "approved")
                 .move(model.REVIEW).move(model.DONE, model.AUTHOR_HUMAN)
                 ) == (1, 1)


@pytest.mark.parametrize("fail", [
    lambda s: s.run(TEST, "failed tests"),
    lambda s: s.run(TEST, "changed the program"),
    lambda s: s.run(TEST, "passed", part=1, parts=2)
               .run(TEST, "failed tests", part=2, parts=2),
    lambda s: s.run(TEST, "passed").check("failed"),
    lambda s: s.run(TEST, "passed").check("failed", kind="start"),
    lambda s: s.run(TEST, "passed").run(REVIEW, "approved")
               .run(REVIEW, "changes asked"),
], ids=["tester", "overstepped", "side by side", "checks", "start", "review"])
def test_whatever_sends_a_build_back_fails_it(fail):
    story = fail(Story().built()).move(model.IN_PROCESS)
    assert score(story) == (0, 1)
    # The second build, by another model, does not mend the first, and is
    # no first try of its own.
    story.built(name="opus").passes()
    assert score(story) == (0, 1)
    assert score(story, name="opus") == (0, 0)


def test_a_build_that_ends_badly_fails():
    assert score(Story().run(BUILD, "failed").built().passes()) == (0, 1)
    assert score(Story().run(BUILD, "blocked")) == (0, 1)


def test_runs_that_never_finished_are_not_the_first_try():
    story = Story()
    for outcome in ("stopped", "interrupted", "could not start",
                    "out of tokens"):
        story.run(BUILD, outcome, name="opus")
    story.built().passes()
    assert score(story) == (1, 1)
    assert [r.model for r in scorecard.rows([story.ticket])
            if r.stage == BUILD] == ["sonnet"]


def test_a_build_not_judged_yet_is_not_counted():
    assert score(Story().built()) == (0, 0)
    assert score(Story().built().run(TEST, "passed")) == (0, 0)
    # A tester that broke says nothing of the build.
    assert score(Story().built().run(TEST, "failed")) == (0, 0)
    # A person took it back, or waved it through, before it was judged.
    assert score(Story().built().move(model.IN_PROCESS, model.AUTHOR_HUMAN)
                 .built(name="opus").passes()) == (0, 0)
    assert score(Story().built().move(model.REVIEW, model.AUTHOR_HUMAN)
                 ) == (0, 0)


def test_the_owner_sending_it_back_counts_but_a_merge_conflict_does_not():
    story = Story().built().passes()
    story.move(model.IN_PROCESS, model.AUTHOR_HUMAN)
    assert score(story) == (0, 1)
    story = Story().built().passes()
    story.move(model.IN_PROCESS, model.AUTHOR_HUMAN, "conflicts in a.py")
    assert score(story) == (1, 1)


def test_a_failed_retest_before_merging_is_not_the_builds():
    story = Story().built().passes().move(model.TESTING, model.AUTHOR_HUMAN)
    story.run(TEST, "failed tests").move(model.IN_PROCESS)
    assert score(story) == (1, 1)


# -- a design's first pass --------------------------------------------------------
def test_a_design_passes_its_bars_and_its_review():
    assert score(Story().run(DESIGN, "short").run(DESIGN, "complete"),
                 DESIGN) == (0, 1)
    assert score(Story().run(DESIGN, "failed"), DESIGN) == (0, 1)
    assert score(Story().run(DESIGN, "complete").run(LOOK, "changes asked"),
                 DESIGN) == (0, 1)
    assert score(Story().run(DESIGN, "complete").run(LOOK, "failed")
                 .run(LOOK, "approved"), DESIGN) == (1, 1)
    assert score(Story().run(DESIGN, "complete"), DESIGN) == (0, 0)
    assert score(Story().run(DESIGN, "complete").built(), DESIGN) == (1, 1)
    done = Story().run(DESIGN, "complete")
    done.ticket.design_status = model.DESIGN_COMPLETE
    assert score(done, DESIGN) == (1, 1)


# -- totals ---------------------------------------------------------------------------
def test_tokens_runs_and_tickets():
    one = Story().built(used=1000).run(TEST, "failed tests", used=50)
    one.built(used=500).run(BUILD, "stopped", used=100)
    two = Story().built(used=400).passes()
    silent = Story().built().passes()
    got = row([one, two, silent])
    assert (got.runs, got.tickets, got.token_tickets) == (4, 3, 2)
    assert got.per_ticket == 1000                    # (1600 + 400) / 2
    assert row([one], TEST).judged == 0
    assert row([silent]).per_ticket is None          # not told, not 0


def test_docs_tickets_and_unrated_ones():
    manual = Story().built().passes()
    manual.ticket.kind = model.KIND_DOCS
    assert scorecard.rows([manual.ticket]) == []
    rated = Story("complex").built().passes()
    plain = Story("").built(name="").passes()
    got = scorecard.rows([plain.ticket, rated.ticket])
    assert [(r.stage, r.complexity, r.model) for r in got] == [
        (BUILD, "complex", "sonnet"), (BUILD, "", ""),
        (TEST, "complex", "sonnet"), (TEST, "", "sonnet")]


def test_damaged_records_are_survived():
    ticket = Ticket.from_dict({
        "id": "T-1", "runs": [
            None, 3, {}, {"stage": ["x"]}, {"stage": BUILD, "outcome": "done",
                                            "started": "soon", "usage": 7},
            {"stage": BUILD, "outcome": "done", "started": float("nan"),
             "usage": {"in": "many", "total": float("inf")}}],
        "history": [None, {"time": None, "to": "review"}],
        "checks": [{"time": "late", "outcome": "failed"}]})
    got = scorecard.rows([ticket])
    assert [(r.agent, r.runs, r.per_ticket) for r in got] == [("?", 2, None)]


# -- what the engine really writes ----------------------------------------------------
def test_the_engines_own_records_are_read(ws, engine, script, settings):
    settings.review = settings.design_review = True
    settings.max_parallel = 1
    settings.profiles["stub"].models = {"": "sonnet"}
    fine = json.dumps({"summary": "Read it.", "findings": []})
    bad = json.dumps({"summary": "Read it.", "findings": [
        {"file": "a.py", "line": 1, "problem": "It is wrong.",
         "blocking": True}]})
    script.add(LOOK, bad, fine, fine, fine)
    script.add(TEST, "It breaks.\nYARDARM-RESULT: FAIL it breaks")
    script.add(REVIEW, fine, bad, fine, fine)
    project = make(ws)
    started(engine, project)

    def go(title):
        ticket = project.new_ticket(title)
        ticket.complexity_owner = "simple"
        drive(engine, lambda: ticket.column == model.REVIEW)
        settle(engine)
        return ticket

    # Its design is sent back and a tester fails it; the next fails its
    # code review; the third goes straight through.
    tickets = [go("One"), go("Two"), go("Three")]
    card = {r.stage: r for r in scorecard.rows(tickets)}
    assert (card[DESIGN].passed, card[DESIGN].judged) == (2, 3)
    assert (card[BUILD].passed, card[BUILD].judged) == (1, 3)
    assert (card[BUILD].runs, card[BUILD].model) == (5, "sonnet")
    engine.move_ticket(project, tickets[2], model.IN_PROCESS)
    card = {r.stage: r for r in scorecard.rows(tickets)}
    assert (card[BUILD].passed, card[BUILD].judged) == (0, 3)


# -- suggestions ---------------------------------------------------------------------------
def tally(passed, judged, name, complexity="complex", stage=BUILD):
    return scorecard.Row(stage, complexity, "claude", name, judged, judged,
                         passed, judged)


def offered(card, **chosen):
    found = scorecard.suggestions(card, {"claude": AgentProfile(
        "claude", "claude", models=chosen or {"": "sonnet"})})
    return [(s.role, s.model) for s in found]


def test_by_chance():
    assert scorecard.by_chance(5, 5, 2, 5) == pytest.approx(21 / 252)
    assert scorecard.by_chance(5, 5, 5, 5) == 1.0
    assert scorecard.by_chance(0, 5, 0, 5) == 1.0


def test_a_clear_difference_is_suggested():
    assert offered([tally(2, 8, "sonnet"), tally(8, 9, "opus")]) == \
        [("complex", "opus")]
    # Never the one in use, a worse one, or for another complexity.
    assert offered([tally(2, 8, "sonnet"), tally(8, 9, "opus")],
                   complex="opus") == []
    assert offered([tally(2, 8, "sonnet"),
                    tally(8, 9, "opus", "simple")]) == []


@pytest.mark.parametrize("card", [
    [],
    [tally(0, 4, "sonnet"), tally(9, 9, "opus")],        # too few in use
    [tally(0, 9, "sonnet"), tally(4, 4, "opus")],        # too few of it
    [tally(5, 9, "sonnet"), tally(5, 9, "opus")],        # a tie
    [tally(3, 5, "sonnet"), tally(4, 5, "opus")],        # as like as chance
    [tally(0, 9, "sonnet"), tally(9, 9, "")],            # no name to set
])
def test_nothing_is_suggested_without_enough_to_go_by(card):
    assert offered(card) == []


def test_a_designs_model_goes_by_stage_over_every_complexity():
    card = [tally(1, 4, "sonnet", "simple", DESIGN),
            tally(1, 4, "sonnet", "complex", DESIGN),
            tally(4, 4, "fable", "simple", DESIGN),
            tally(4, 4, "fable", "complex", DESIGN)]
    assert offered(card) == [(DESIGN, "fable")]


# -- the screen --------------------------------------------------------------------------------
@pytest.fixture
def app(ws, engine, settings):
    settings.profiles["claude"] = AgentProfile("claude", "claude",
                                               models={"": "sonnet"})
    return App(StubScreen(), ws, engine, settings)


def fill(ws, name="Todo app"):
    project = make(ws, name)
    for index in range(16):
        story = Story("complex", name="opus" if index < 8 else "sonnet")
        story.built(used=1000)
        if index < 8:
            story.passes()
        else:
            story.run(TEST, "failed tests").move(model.IN_PROCESS)
        story.ticket.id = f"{project.key}-{index + 1:03d}"
        project.tickets[story.ticket.id] = story.ticket
    return project


def shot(app, keys=(), rows=40, cols=100):
    def run(stdscr):
        app.stdscr = stdscr
        app.draw()
        for key in keys:
            app.handle_key(ord(key) if isinstance(key, str) else key)
            app.draw()
        return screen_text(stdscr)
    return with_curses_screen(rows, cols, run)


def test_the_screen_shows_one_project_or_all(app, ws):
    first = fill(ws)
    fill(ws, "Notes")
    app.act("scorecard")
    text = shot(app)
    assert "Scorecard" in text and "every project" in text
    assert "16 of 16 100%" in text and "0 of 16 0%" in text
    app.act("back")
    app.act("projects")
    app.views[0].select(app, first)
    app.act("board")
    app.act("scorecard")
    text = shot(app)
    assert "8 of 8 100%" in text and "claude opus" in text
    assert "claude: opus for complex tickets" in text
    assert "16 of 16 100%" in shot(app, "a")
    assert "8 of 8 100%" in shot(app, "a")


def test_it_opens_with_no_projects(app):
    app.act("scorecard")
    assert "Nothing to show yet" in shot(app)
    assert "Nothing to show yet" in shot(app, "a")


def test_every_row_fits_eighty_columns():
    card = [tally(3, 4, "a-very-long-model-name-from-somewhere-20261228"),
            tally(110, 120, "opus"), tally(0, 0, "", ""),
            tally(0, 0, "opus", "moderate", TEST)]
    lines = ["".join(text for text, _ in doc)
             for doc in scorecard_document(card, [], 74)]
    assert max(len(line) for line in lines) <= 74
    text = "\n".join(lines)
    assert "3 of 4 few" in text and "110 of 120 91%" in text
    assert "(its default)" in text and "not rated" in text
    assert "not told" in text


def test_a_suggestion_is_set_once_agreed_to(app, ws, monkeypatch):
    config.ensure_config()
    config.save_value("agent:claude", "model", "sonnet")
    app.reload_settings()
    fill(ws)
    app.act("scorecard")
    said = ScriptedDialogs(monkeypatch, confirm=[False, True])
    shot(app, [10])
    assert config.load().profiles["claude"].models == {"": "sonnet"}
    assert "in every project" in said.seen[0][2]
    assert "testing and code review" in said.seen[0][2]
    shot(app, [10])
    assert config.load().profiles["claude"].models == {
        "": "sonnet", "complex": "opus"}
    assert isinstance(app.view, ScorecardView) and app.view.offers == []
    shot(app, [10])                                  # none left: no dialog
    assert "no model to suggest" in app.message
