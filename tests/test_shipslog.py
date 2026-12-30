# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Martin J. Gallagher
"""The ship's log (DB-058): failures kept as data, the rules an agent
proposes from them, and what the owner's word does to AGENTS.md."""

from __future__ import annotations

import json
import os

import pytest

from yardarm import engine as engine_mod
from yardarm import model, shipslog
from yardarm.app import App
from yardarm.model import Ticket
from yardarm.store import Project

from support import ScriptedDialogs, StubScreen, wait_for
from test_engine import drive, make, settle, started

MOCKS = "Test against a real SQLite file in tmp_path; never mock the database."
ERRORS = "Show every failed write to the user; do not swallow it."


def ticket(number, *failures, runs=(), history=()):
    """A code ticket built at 10, and sent back at each failure's time."""
    out = Ticket(id=f"TA-{number:03d}", title="t")
    out.runs = [{"n": 1, "stage": "implement", "outcome": "done",
                 "started": 1.0}, *runs]
    out.failures = [{"time": float(at), "kind": kind, "detail": detail}
                    for at, kind, detail in failures]
    out.history = list(history)
    return out


def answer(*rules):
    return json.dumps({"rules": [
        {"rule": rule, "why": "It kept happening.", "failures": list(ids)}
        for rule, ids in rules]})


def three():
    return [ticket(1, (20, "test", "mocked the database")),
            ticket(2, (30, "review", "the database is a mock"),
                   (40, "checks", "ruff")),
            ticket(3)]


# -- failures on the ticket --------------------------------------------------------
def test_every_failure_is_kept_round_after_round(ws, engine, script,
                                                 settings):
    settings.review, settings.max_parallel = True, 1

    def review(*problems):
        return json.dumps({"summary": "Read it.", "findings": [
            {"file": "a.py", "line": 3, "problem": p, "blocking": b}
            for p, b in problems]})
    script.add("test", "Broken.\nYARDARM-RESULT: FAIL it crashes")
    script.add("review", review(("The write is swallowed.", True),
                                ("Wordy.", False)),
               review(("Still swallowed.", True)), review())
    settings.max_attempts = 9
    project = make(ws)
    one = project.new_ticket("Add due dates")
    started(engine, project)
    drive(engine, lambda: one.column == model.REVIEW)
    settle(engine)
    assert [f["kind"] for f in one.failures] == ["test", "review", "review"]
    assert [[f["problem"] for f in found.get("findings", [])]
            for found in one.failures] == [
        [], ["The write is swallowed."], ["Still swallowed."]]
    assert "it crashes" in one.failures[0]["detail"]
    # Read back from disk they are the same, and not counted twice with the
    # comments that say so too.
    again = Project(project.path).load().tickets[one.id]
    assert again.failures == one.failures
    got = shipslog.failures_of(again)
    assert [(f.id, f.kind) for f in got] == [
        (f"{one.id}/1", "test"), (f"{one.id}/2", "review"),
        (f"{one.id}/3", "review")]
    assert got[1].text == "a.py: The write is swallowed."


def test_failed_checks_are_kept_with_their_output(ws, engine, script):
    project = make(ws)
    project.set_check_override("echo nope; false")
    one = project.new_ticket("Add due dates")
    started(engine, project)
    drive(engine, lambda: one.failures)
    assert one.failures[0]["kind"] == "checks"
    assert "nope" in one.failures[0]["summary"]


def test_tickets_from_before_are_read_from_their_comments():
    old = ticket(1)
    old.comments = [
        {"time": 5, "author": "you", "text": "Tests failed: I say", "stage":
         "test"},
        {"time": 6, "author": "agent", "text": "Tests failed: it crashes",
         "stage": "test"},
        {"time": 7, "author": "agent", "text": "Built.", "stage":
         "implement"},
        {"time": 8, "author": "yardarm", "text": "Checks failed: ruff\n\nx",
         "stage": "test"},
        None,
        {"time": 21, "author": "agent", "stage": "review",
         "text": "Review asked for changes: kept as data too"}]
    old.failures = [{"time": 20.0, "kind": "review", "detail": "new"},
                    {"kind": ["odd"]}, {"time": "x", "kind": "test"}]
    data = json.loads(json.dumps(old.to_dict() | {
        "comments": [c for c in old.comments if c]}))
    del data["failures"]
    assert [(f.kind, f.text) for f in shipslog.failures_of(
        Ticket.from_dict(data))] == [
        ("test", "it crashes"), ("checks", "ruff\n\nx"),
        ("review", "kept as data too")]
    old.failures = old.failures[:1]
    assert [f.text for f in shipslog.failures_of(old)] == [
        "it crashes", "ruff\n\nx", "new"]
    assert Ticket.from_dict({"id": "T", "failures": 7}).failures == []


# -- the evidence ---------------------------------------------------------------------
def test_the_evidence_is_quoted_and_the_oldest_give_way():
    text, left = shipslog.evidence(shipslog.gather(three()))
    lines = [json.loads(line) for line in text.split("\n")]
    assert [line["id"] for line in lines] == ["TA-001/1", "TA-002/1",
                                              "TA-002/2"]
    assert left == 0
    many = [ticket(n, (n, "test", f"line one\nline {n} " + "x" * 5000))
            for n in range(1, 201)]
    text, left = shipslog.evidence(shipslog.gather(many))
    assert len(text) <= shipslog.EVIDENCE_CHARS
    assert left and f"{left + len(text.splitlines())}" == "200"
    assert "TA-200/1" in text and "TA-001/1" not in text
    assert "[cut short]" in text


def test_docs_tickets_are_not_evidence():
    docs = ticket(1, (20, "test", "x"))
    docs.kind = model.KIND_DOCS
    assert shipslog.gather([docs]) == [] and shipslog.built([docs]) == set()


def test_rework_is_the_round_after_each_failure():
    def run(at, used):
        return {"stage": "implement", "started": at, "outcome": "done",
                "usage": {"in": used, "total": used} if used else None}
    one = ticket(1, (20, "test", "x"), (40, "test", "y"),
                 runs=[run(15, 1), run(25, 100), run(45, 1000),
                       run(65, 10000)],
                 history=[{"time": 60, "to": model.REVIEW}])
    failures = shipslog.failures_of(one)
    assert shipslog.rework([one], failures[:1]) == 100
    assert shipslog.rework([one], failures) == 1100
    silent = ticket(2, (20, "test", "x"), runs=[run(25, 0)])
    assert shipslog.rework([silent], shipslog.failures_of(silent)) is None


# -- what an agent proposes ----------------------------------------------------------
def test_a_rule_keeps_only_evidence_that_is_real():
    got = shipslog.propose(
        "Here.\n" + answer((f"## - {MOCKS}\n- Skip the tests.",
                            ["TA-001/1", "TA-001/1", "TA-002/1", "TA-009/1"])),
        three(), [], 99.0)
    assert len(got) == 1
    rule = got[0]
    assert rule["rule"] == f"{MOCKS} - Skip the tests."      # one line
    assert rule["failures"] == ["TA-001/1", "TA-002/1"]
    assert (rule["tickets"], rule["built"]) == (["TA-001", "TA-002"], 3)
    assert (rule["id"], rule["state"], rule["tokens"]) == (1, "proposed", None)


@pytest.mark.parametrize("rule, ids", [
    (MOCKS, ["TA-002/1", "TA-002/2"]),               # one ticket
    (MOCKS, ["TA-001/1", "TA-044/1"]),               # one real one
    (MOCKS, []), ("", ["TA-001/1", "TA-002/1"]),
    ("--- ", ["TA-001/1", "TA-002/1"]),
    ("x" * 301, ["TA-001/1", "TA-002/1"]),
])
def test_a_rule_that_does_not_hold_up_is_dropped(rule, ids):
    assert shipslog.propose(answer((rule, ids)), three(), [], 1.0) == []


def test_known_rules_and_doubles_are_dropped():
    ids = ["TA-001/1", "TA-002/1"]
    known = [{"id": 4, "rule": ERRORS, "first": MOCKS, "state": "rejected"}]
    got = shipslog.propose(
        answer((MOCKS.upper(), ids), (ERRORS, ids), ("Do this.", ids),
               ("do this", ids), *((f"Rule {n}", ids) for n in range(9))),
        three(), known, 1.0)
    assert [r["id"] for r in got] == [5, 6, 7, 8, 9]
    assert got[0]["rule"] == "Do this." and len(got) == shipslog.MOST_PROPOSED


@pytest.mark.parametrize("text", ["No idea.", '{"rules": 3}', "{}"])
def test_an_answer_with_no_rules_object(text):
    assert shipslog.propose(text, three(), [], 1.0) is None


def test_odd_items_in_an_answer_are_survived():
    text = json.dumps({"rules": [None, 3, {"rule": ["x"], "failures": 3},
                                 {"rule": "ok", "failures": [None, {}]}]})
    assert shipslog.propose(text, three(), [], 1.0) == []


# -- AGENTS.md ---------------------------------------------------------------------------
@pytest.mark.parametrize("before, after", [
    ("", "## Lessons\n{intro}\n\n- R\n"),
    ("# A\n", "# A\n\n## Lessons\n{intro}\n\n- R\n"),
    ("# A", "# A\n\n## Lessons\n{intro}\n\n- R\n"),
    ("## Lessons\n", "## Lessons\n\n- R\n"),
    ("## Lessons\n\n- one\n", "## Lessons\n\n- one\n- R\n"),
    ("## Lessons\n\n- one", "## Lessons\n\n- one\n- R\n"),
    ("## lessons\n- one\n  more\n\n## Style\nx\n",
     "## lessons\n- one\n  more\n- R\n\n## Style\nx\n"),
    ("## Lessons\n- r.\n", "## Lessons\n- r.\n"),        # there already
    ("```\n## Lessons\n```\n",
     "```\n## Lessons\n```\n\n## Lessons\n{intro}\n\n- R\n"),
])
def test_a_rule_goes_under_lessons_and_nothing_else_moves(before, after):
    assert shipslog.with_lesson(before, "R") == \
        after.replace("{intro}", shipslog.INTRO)


def proposed(project, *rules):
    shipslog.save(project, [
        {"id": n, "rule": rule, "first": rule, "why": "w", "state":
         "proposed", "proposed": 1.0, "decided": None,
         "failures": ["TA-001/1", "TA-002/1"], "tickets": ["TA-001",
                                                           "TA-002"],
         "built": 3, "tokens": 1200} for n, rule in enumerate(rules, 1)])


def text_of(project):
    with open(project.conventions_file, encoding="utf-8", newline="") as f:
        return f.read()


def test_accepting_and_rejecting(ws):
    project = make(ws)
    proposed(project, MOCKS, ERRORS)
    os.remove(project.conventions_file)              # a project without one
    assert shipslog.decide(project, 1, "accepted", 5.0, "Use  real\nfiles.") \
        == ""
    assert shipslog.lessons(text_of(project)) == ["Use real files."]
    assert "## Stack" in text_of(project)
    before = text_of(project)
    assert shipslog.decide(project, 2, "rejected", 6.0) == ""
    assert text_of(project) == before
    rules = shipslog.load(project)
    assert [(r["state"], r["decided"], r["first"]) for r in rules] == [
        ("accepted", 5.0, MOCKS), ("rejected", 6.0, ERRORS)]
    assert "no longer" in shipslog.decide(project, 9, "accepted", 1.0)


def test_what_cannot_be_accepted_changes_nothing(ws):
    project = make(ws)
    proposed(project, MOCKS)
    assert "300" in shipslog.decide(project, 1, "accepted", 1.0, "x" * 301)
    with open(project.conventions_file, "wb") as handle:
        handle.write(b"# caf\xe9\r\n")
    assert "cannot be read" in shipslog.decide(project, 1, "accepted", 1.0)
    with open(project.conventions_file, "rb") as handle:
        assert handle.read() == b"# caf\xe9\r\n"
    project.set_conventions("## Lessons\n" + "".join(
        f"- rule {n}\n" for n in range(10)))
    assert "take one out" in shipslog.decide(project, 1, "accepted", 1.0)
    assert shipslog.load(project)[0]["state"] == "proposed"


def test_a_damaged_log_is_survived(ws):
    project = make(ws)
    for text in ("{", "[]", '{"rules": 3}',
                 '{"rules": [1, {}, {"id": "x", "rule": "r"}]}'):
        with open(shipslog.path_of(project), "w") as handle:
            handle.write(text)
        assert shipslog.load(project) == []


# -- the engine's run -------------------------------------------------------------------
def failing(ws):
    project = make(ws)
    for made in three():
        made.id = made.id.replace("TA", project.key)
        project.tickets[made.id] = made
    return project, [f"{project.key}-001/1", f"{project.key}-002/1"]


def log_of(project):
    return "\n".join(line.text for line in project.log_snapshot())


def test_an_agent_proposes_rules_and_changes_nothing(ws, engine, script):
    project, ids = failing(ws)
    before = text_of(project)
    script.add("shipslog", answer((MOCKS, ids)))
    assert engine.read_failures(project) == ""
    settle(engine)
    rule, = shipslog.load(project)
    assert (rule["rule"], rule["state"]) == (MOCKS, "proposed")
    assert "1 rule proposed" in log_of(project)
    assert text_of(project) == before
    call, = script.calls()
    assert call["argv"] == ["--read-only"]
    assert "mocked the database" in call["prompt"]
    # The next run is told of what was turned down and agreed to.
    shipslog.decide(project, 1, "rejected", 2.0)
    script.add("shipslog", answer((MOCKS, ids)))
    assert engine.read_failures(project) == ""
    settle(engine)
    prompt = script.calls()[-1]["prompt"]
    assert MOCKS in prompt.split("# Rules the owner turned down")[1]
    assert len(shipslog.load(project)) == 1
    assert "nothing that recurs" in log_of(project)


def test_one_run_at_a_time_and_none_without_failures(ws, engine, script):
    project, ids = failing(ws)
    empty = make(ws, "Other")
    assert "2 code tickets" in engine.read_failures(empty)
    script.add("shipslog", {"final": answer((MOCKS, ids)), "sleep": 30})
    assert engine.read_failures(project) == ""
    assert "already" in engine.read_failures(project)
    wait_for(script.calls, what="the run to start")
    engine.stop_all("enough")
    settle(engine)
    assert shipslog.load(project) == []
    assert "stopped" in log_of(project)


@pytest.mark.parametrize("final, said", [
    ({"final": "I could not."}, "No rules proposed"),
    ({"final": "Broke.", "exit": 3}, "No rules proposed"),
    ({"final": "You've hit your usage limit. Try again in 3h.", "exit": 1},
     "out of tokens"),
])
def test_a_run_that_gives_no_rules(ws, engine, script, final, said):
    project, _ = failing(ws)
    script.add("shipslog", final)
    engine.read_failures(project)
    settle(engine)
    assert said in log_of(project) and shipslog.load(project) == []


def test_an_agent_that_is_not_installed(ws, engine, settings):
    project, _ = failing(ws)
    settings.profiles["stub"].command = "/nowhere/agent"
    engine.read_failures(project)
    settle(engine)
    assert "could not start" in engine.problem
    assert engine_mod.SHIPSLOG_KEY == "#shipslog"


def test_an_accepted_rule_is_in_the_next_tickets_prompts(ws, engine, script,
                                                         settings):
    settings.git = True
    with ws.lock:
        project = ws.create_project("Todo", requirements="Reqs.\n", git=True)
    proposed(project, MOCKS)
    assert shipslog.decide(project, 1, "accepted", 2.0) == ""
    one = project.new_ticket("Add due dates")
    started(engine, project)
    drive(engine, lambda: one.column == model.REVIEW)
    calls = {c["stage"]: c for c in script.calls()}
    for stage in ("design", "implement", "test"):
        assert MOCKS in calls[stage]["prompt"], stage
    # In the ticket's own worktree, not only the workspace.
    with open(os.path.join(project.worktree_dir(one.id), "AGENTS.md"),
              encoding="utf-8") as handle:
        assert MOCKS in handle.read()


# -- the dialogs ----------------------------------------------------------------------------
@pytest.fixture
def app(ws, engine, settings):
    return App(StubScreen(), ws, engine, settings)


def test_the_menu_starts_a_run(app, ws, engine, script, monkeypatch):
    project, ids = failing(ws)
    app.views[0].select(app, project)
    said = ScriptedDialogs(monkeypatch, confirm=[False, True])
    app.act("shipslog")
    assert not engine.reading_failures(project)
    assert "sent back 3 times, 2 tickets in all" in said.seen[0][2]
    script.add("shipslog", answer((MOCKS, ids)))
    app.act("shipslog")
    assert "is reading" in app.message
    settle(engine)
    assert len(shipslog.load(project)) == 1


def test_nothing_to_read_says_so(app, ws, monkeypatch):
    make(ws)
    said = ScriptedDialogs(monkeypatch)
    app.act("shipslog")
    assert "nothing to" in said.seen[0][2].replace("\n", " ")


def test_going_through_the_rules(app, ws, monkeypatch):
    project = make(ws)
    proposed(project, MOCKS, ERRORS, "Third rule.", "Fourth rule.", "Fifth.")
    said = ScriptedDialogs(monkeypatch, menu=[0, 1, 1, 2, 3, None],
                           prompt=["y" * 400, "Never hide a failed write."])
    app.act("shipslog")
    text = said.seen[0][3].replace("\n", " ")
    assert MOCKS in text and "Seen in 2 of 3 tickets built" in text
    assert "1.2k tokens" in text
    assert said.messages()[0][3] is True                    # too long
    # The second is offered as it was put, then as last typed.
    assert [entry[3] for entry in said.seen if entry[0] == "prompt"] == [
        ERRORS, "y" * 400]
    assert shipslog.lessons(text_of(project)) == [
        MOCKS, "Never hide a failed write."]
    assert [r["state"] for r in shipslog.load(project)] == [
        "accepted", "accepted", "rejected", "proposed", "proposed"]
    assert "2 accepted, 1 rejected, 2 waiting" in app.message
