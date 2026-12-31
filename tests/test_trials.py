# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Martin J. Gallagher
"""Sea trials (DB-060): two agents build one ticket, and the best is kept.
Real git, the real engine, and the stand-in agent."""

from __future__ import annotations

import json
import os
import subprocess

import pytest

from yardarm import branches, model, prompts, scorecard, shipslog, trials
from yardarm.app import App
from yardarm.model import Ticket
from yardarm.store import Project
from yardarm.views import ScorecardView, TicketView, ticket_document

from support import (ScriptedDialogs, StubScreen, good_design, stub_profile,
                     wait_for)
from test_engine import settle, started

PASS = "Fine.\nYARDARM-RESULT: PASS"
FAIL = "Broken.\nYARDARM-RESULT: FAIL it crashes"
PICKS = [("stub", "one"), ("other", "two")]


def build(name, text="x\n", extra=""):
    return {"final": f"Built {name}.\n{extra}YARDARM-RESULT: DONE",
            "write": {name: text}}


def judge(better, reasons="It handles the empty list."):
    return json.dumps({"better": better, "reasons": reasons})


@pytest.fixture
def project(ws, settings):
    settings.git, settings.max_parallel = True, 1
    settings.profiles["other"] = stub_profile("other")
    with ws.lock:
        return ws.create_project("Todo app", requirements="Reqs.\n")


@pytest.fixture
def ticket(project):
    return designed(project)


def designed(project, title="Add due dates"):
    out = project.new_ticket(title)
    out.design = good_design()
    out.design_status = model.DESIGN_COMPLETE
    project.save_ticket(out)
    return out


def begin(engine, project, ticket):
    assert engine.start_trial(project, ticket, PICKS) == ""
    started(engine, project)
    return trials.sides(project, ticket)


def drive(engine, until, steps=30):
    for _ in range(steps):
        if until():
            return
        with engine.lock:
            for project in engine.ws.projects.values():
                for each in [*project.tickets.values(),
                             *project.entrants.values()]:
                    each.retry_after = 0.0
            engine.problem_until = 0.0
        engine.tick()
        settle(engine)
    assert until(), "the trial never got there"


def git(project, *args):
    return subprocess.run(["git", *args], cwd=project.workspace_dir,
                          capture_output=True, text=True,
                          check=True).stdout.strip()


def names(project):
    return set(git(project, "for-each-ref", "--format=%(refname:short)",
                   "refs/heads/yardarm").split())


def log_of(project):
    return "\n".join(line.text for line in project.log_snapshot())


def reload(project):
    return Project(project.path).load()


# -- how it ends -------------------------------------------------------------------
def test_both_pass_and_the_judge_recommends_one(ws, engine, script, settings,
                                                project, ticket):
    settings.review = True
    script.add("implement", build("a.py"), build("b.py"))
    script.add("judge", judge(1))
    a, b = begin(engine, project, ticket)
    assert (a.id, b.id) == (f"{ticket.id}-A", f"{ticket.id}-B")
    assert git(project, "rev-parse", f"yardarm/{a.id}") == \
        git(project, "rev-parse", f"yardarm/{b.id}")
    assert git(project, "rev-parse", "--short", "HEAD") and \
        ticket.trial["base"] == git(project, "rev-parse", "HEAD")
    assert set(project.tickets) == {ticket.id}          # never on the board
    assert ticket.column == model.IN_PROCESS
    drive(engine, lambda: ticket.column == model.REVIEW)

    # The same steps for both, each in its own worktree; its own agent
    # builds, and the project's judges both.
    stages = ["implement", "test", "review"]
    for entrant, agent, chosen in ((a, "stub", "one"), (b, "other", "two")):
        assert [r["stage"] for r in entrant.runs][:2] == stages[:2]
        assert {r["stage"] for r in entrant.runs} == set(stages)
        first, *rest = entrant.runs
        assert (first["agent"], first["model"]) == (agent, chosen)
        assert {r["agent"] for r in rest} == {"stub"}
        assert not any(r.get("model") for r in rest)
    for call in script.calls():
        if call["stage"] in stages:
            assert os.path.basename(call["cwd"]) in (a.id, b.id)
            assert "trial" not in call["prompt"].lower()
            assert b.id not in call["prompt"] and a.id not in call["prompt"]
            assert f"ID: {ticket.id}\n" in call["prompt"]
            assert f"- {ticket.id} [" not in call["prompt"]

    # The judge sees both changes and no names.
    asked, = [c for c in script.calls() if c["stage"] == "judge"]
    assert asked["argv"] == ["--read-only"]
    text = asked["prompt"]
    assert "a.py" in text and "b.py" in text
    for hidden in (a.id, b.id, "other", "stub", "two"):
        assert hidden not in text.split("# Solution 1")[1].split(
            "# What to weigh")[0]
    order = ticket.trial["order"]
    winner = project.entrants[order[0]]
    assert text.index(f"+++ b/{'a' if order[0] == a.id else 'b'}.py") < \
        text.index(f"+++ b/{'b' if order[0] == a.id else 'a'}.py")
    assert ticket.trial["state"] == trials.SETTLED
    assert ticket.trial["winner"] == winner.id
    loser = b if winner is a else a
    assert names(project) == {f"yardarm/{ticket.id}", f"yardarm/{loser.id}"}
    assert "handles the empty list" in ticket.comments[-1]["text"]

    # Done merges the winner alone, and then the other is removed.
    engine.move_ticket(project, ticket, model.DONE)
    assert ticket.column == model.DONE
    engine.tick()
    kept = "a.py" if winner is a else "b.py"
    there = os.listdir(project.workspace_dir)
    assert kept in there and not {"a.py", "b.py"} - {kept} & set(there)
    assert names(project) == set()
    assert not os.listdir(project.worktrees_dir)
    assert "was not kept; removed" in log_of(project)
    assert trials.gone(a) and trials.gone(b)
    # What it cost stays counted, and the record readable.
    assert set(reload(project).entrants) == {a.id, b.id}


def test_the_order_the_judge_sees_is_what_counts(ws, engine, script, project,
                                                 ticket, monkeypatch):
    monkeypatch.setattr("yardarm.engine.random.shuffle",
                        lambda items: items.reverse())
    script.add("implement", build("a.py"), build("b.py"))
    script.add("judge", judge("2"))
    a, b = begin(engine, project, ticket)
    drive(engine, lambda: ticket.column == model.REVIEW)
    assert ticket.trial["order"] == [b.id, a.id]
    assert ticket.trial["winner"] == a.id


def test_the_one_that_passes_wins(ws, engine, script, project, ticket):
    script.add("implement", build("a.py"), build("a.py", "fixed\n"),
               build("b.py", extra="YARDARM-RUN: python3 b.py\n"))
    script.add("test", FAIL, FAIL, PASS)
    a, b = begin(engine, project, ticket)
    drive(engine, lambda: ticket.column == model.REVIEW)
    # One round of fixing, and it is out.
    assert (a.column, len(a.failures)) == (model.BLOCKED, 2)
    assert ticket.trial["winner"] == b.id
    assert not any(c["stage"] == "judge" for c in script.calls())
    assert ticket.run_command == "python3 b.py"
    assert ticket.failures == []
    # Its files stay where they were built, and are the ticket's now.
    assert project.worktree_dir(ticket.id) == os.path.join(
        project.worktrees_dir, b.id)
    # The owner sees both, and takes the other all the same.
    assert "a.py" in open(trials.write_diff(project, ticket, a)).read()
    assert "b.py" in open(trials.write_diff(project, ticket, b)).read()
    assert engine.choose_entrant(project, ticket, a) == ""
    assert ticket.column == model.IN_PROCESS
    assert names(project) == {f"yardarm/{ticket.id}", f"yardarm/{b.id}"}
    assert git(project, "show", f"yardarm/{ticket.id}:a.py") == "fixed"
    assert [f["entrant"] for f in ticket.failures] == [a.id, a.id]
    script.add("implement", build("a.py", "right\n"))
    drive(engine, lambda: ticket.column == model.REVIEW)
    last = [c for c in script.calls() if c["stage"] == "implement"][-1]
    assert "it crashes" in last["prompt"] and last["cwd"].endswith(a.id)
    # And back again.
    assert engine.choose_entrant(project, ticket, b) == ""
    assert ticket.column == model.REVIEW and ticket.failures == []
    engine.move_ticket(project, ticket, model.DONE)
    engine.tick()
    assert "b.py" in os.listdir(project.workspace_dir)
    assert "a.py" not in os.listdir(project.workspace_dir)
    assert names(project) == set()


def test_none_pass_and_the_owner_chooses(ws, engine, script, project, ticket):
    script.add("implement", *[build("a.py")] * 2, *[build("b.py")] * 2)
    script.add("test", *[FAIL] * 4)
    a, b = begin(engine, project, ticket)
    drive(engine, lambda: ticket.column == model.BLOCKED)
    assert ticket.trial["state"] == trials.CHOOSE
    before = len(script.calls())
    engine.tick()
    settle(engine)
    assert len(script.calls()) == before
    assert trials.write_diff(project, ticket, a)
    # Nothing of its own to go on with, so it goes nowhere but aside.
    for column in (model.IN_PROCESS, model.DONE):
        engine.move_ticket(project, ticket, column)
        assert ticket.column == model.BLOCKED
    assert engine.choose_entrant(project, ticket, b) == ""
    assert ticket.column == model.IN_PROCESS and ticket.attempts == 0
    drive(engine, lambda: ticket.column == model.REVIEW)


def test_the_judge_gives_no_answer(ws, engine, script, project, ticket):
    script.add("judge", "They are both nice.", judge(3))
    begin(engine, project, ticket)
    drive(engine, lambda: ticket.column == model.BLOCKED)
    assert "gave no answer" in ticket.trial["reason"]
    a, _ = trials.sides(project, ticket)
    assert engine.choose_entrant(project, ticket, a) == ""
    assert ticket.column == model.REVIEW


def test_an_entrant_out_of_tokens_or_missing_waits(ws, engine, script,
                                                   settings, project, ticket):
    script.add("implement", {"final": "You've hit your usage limit. Try "
                                      "again in 3h.", "exit": 1})
    a, b = begin(engine, project, ticket)
    engine.tick()
    settle(engine)
    assert a.column == model.IN_PROCESS and a.attempts == 0
    assert "stub" in engine.tokens_waiting()
    assert "stub's wait for tokens" in engine.retry_now(project, ticket)
    settings.profiles["other"].command = "/nowhere/agent"
    settings.max_parallel = 2
    engine.tick()
    settle(engine)
    assert "other could not start" in engine.problem, log_of(project)
    assert b.column == model.IN_PROCESS and not trials.passed(b)
    settings.profiles["other"].command = stub_profile().command
    drive(engine, lambda: ticket.column == model.REVIEW)


# -- side by side, stopped and started ----------------------------------------------
def test_both_run_at_once_and_hold_cancel_and_pause_act_on_both(
        ws, engine, script, settings, project, ticket):
    settings.max_parallel = 4
    slow = dict(build("x.py"), sleep=30)
    script.add("implement", *[slow] * 6)          # three goes of two
    a, b = begin(engine, project, ticket)

    def running():
        before = len(script.calls())
        engine.tick()
        assert len(engine.live()) == 2, log_of(project)
        wait_for(lambda: len(script.calls()) == before + 2, what="both")
        assert engine.runs_going() == 2
        assert engine.task_for(project, ticket.id) is not None
    running()
    assert engine.hold_ticket(project, ticket, True)
    settle(engine)
    engine.tick()
    assert not engine.tasks
    engine.hold_ticket(project, ticket, False)
    running()
    engine.pause_project(project, True)
    settle(engine)
    engine.start_project(project)
    running()
    engine.move_ticket(project, ticket, model.CANCELLED)
    settle(engine)
    engine.tick()
    assert not engine.tasks and len(names(project)) == 2   # nothing lost
    engine.move_ticket(project, ticket, model.IN_PROCESS)
    drive(engine, lambda: ticket.column == model.REVIEW)


def test_max_parallel_of_one_and_the_projects_limit(ws, engine, script,
                                                    settings, project,
                                                    ticket):
    # The trial is one ticket to the project's limit, two runs to the
    # machine's.
    settings.max_parallel, project.parallel = 4, 1
    first = designed(project, "Another, which waits its turn")
    begin(engine, project, ticket)
    engine.tick()
    assert {key for _, key in engine.tasks} == {
        f"{ticket.id}-A", f"{ticket.id}-B"}
    settle(engine)
    assert not first.runs
    settings.max_parallel = 1
    engine.tick()
    assert len(engine.tasks) <= 1
    first.held = True
    drive(engine, lambda: ticket.column == model.REVIEW)


def test_the_token_cap_counts_both(ws, engine, script, settings, project,
                                   ticket):
    a, b = begin(engine, project, ticket)
    a.runs = [{"n": 1, "stage": "implement", "outcome": "done",
               "usage": {"in": 700, "out": 0}}]
    b.runs = [dict(a.runs[0])]
    settings.ticket_tokens = 1000
    assert project.ticket_usage(ticket).tokens == 1400
    engine.tick()
    settle(engine)
    assert ticket.column == model.BLOCKED and "token cap" in \
        ticket.history[-1]["why"]
    engine.tick()
    assert not engine.tasks
    # Moved back it has a fresh allowance, and the trial goes on.
    engine.move_ticket(project, ticket, model.IN_PROCESS)
    drive(engine, lambda: ticket.column == model.REVIEW)


def test_calling_it_off(ws, engine, script, project, ticket):
    script.add("implement", dict(build("a.py"), sleep=30))
    begin(engine, project, ticket)
    engine.tick()
    wait_for(script.calls, what="the run to start")
    engine.end_trial(project, ticket)
    settle(engine)
    engine.pause_project(project, True)
    engine.tick()                               # paused, it is cleared too
    assert names(project) == set() and ticket.trial == {}
    assert ticket.column == model.BACKLOG
    # It can have another, whose entrants are not taken for the old ones.
    c, d = begin(engine, project, ticket)
    assert (trials.side(c), trials.side(d)) == ("C", "D")
    drive(engine, lambda: ticket.column == model.REVIEW)


@pytest.mark.parametrize("stage", ["implement", "test", "judge"])
def test_a_restart_in_the_middle_carries_on(ws, engine, script, settings,
                                            project, ticket, stage):
    script.add(stage, {"final": "?", "sleep": 30})
    begin(engine, project, ticket)
    for _ in range(12):
        engine.tick()
        if engine.tasks and next(iter(engine.tasks.values())).stage == stage:
            wait_for(lambda: script.calls()[-1:] and
                     script.calls()[-1]["stage"] == stage, what="the run")
            break
        settle(engine)
    engine.shutdown(grace=5)
    ws.load()
    again = ws.projects[project.slug]
    found = again.tickets[ticket.id]
    engine.recover()
    assert len(names(again)) == 2 and trials.unsettled(found)
    drive(engine, lambda: found.column == model.REVIEW)
    assert found.trial["state"] == trials.SETTLED


def test_a_stop_while_branches_change_hands_is_put_right(ws, engine, script,
                                                         project, ticket):
    a, b = begin(engine, project, ticket)
    repo = project.workspace_dir
    before = names(project)
    assert branches.rename(repo, a.id, ticket.id) == ""       # no winner yet
    trials.mend(project, ticket)
    assert names(project) == before
    drive(engine, lambda: ticket.column == model.REVIEW)
    winner = project.entrants[ticket.trial["winner"]]
    loser = b if winner is a else a
    settled = names(project)
    head = git(project, "rev-parse", f"yardarm/{ticket.id}")
    branches.rename(repo, ticket.id, winner.id)                # half way
    trials.mend(project, ticket)
    assert names(project) == settled
    branches.rename(repo, ticket.id, winner.id)                # and all of it
    branches.rename(repo, loser.id, ticket.id)
    engine.recover()
    assert names(project) == settled
    assert git(project, "rev-parse", f"yardarm/{ticket.id}") == head


def test_the_workspace_moving_on_means_the_usual_re_test(ws, engine, script,
                                                         project, ticket):
    begin(engine, project, ticket)
    drive(engine, lambda: ticket.column == model.REVIEW)
    with open(os.path.join(project.workspace_dir, "new.py"), "w") as handle:
        handle.write("new\n")
    branches.commit_workspace(project.workspace_dir, "new")
    engine.move_ticket(project, ticket, model.DONE)
    assert ticket.column == model.TESTING
    drive(engine, lambda: ticket.column == model.DONE)
    engine.tick()
    assert names(project) == set()


def test_cancelled_after_a_winner_keeps_only_the_winner(ws, engine, script,
                                                        project, ticket):
    begin(engine, project, ticket)
    drive(engine, lambda: ticket.column == model.REVIEW)
    engine.move_ticket(project, ticket, model.CANCELLED)
    engine.tick()
    assert names(project) == {f"yardarm/{ticket.id}"}
    assert os.path.isdir(project.worktree_dir(ticket.id))
    engine.recover()                            # tidying leaves it be
    assert os.path.isdir(project.worktree_dir(ticket.id))


def test_removed_work_can_be_brought_back(ws, project):
    repo, path = project.workspace_dir, project.worktree_dir("TA-009-A")
    assert branches.open_worktree(repo, path, "TA-009-A")[0]
    with open(os.path.join(path, "loose.py"), "w") as handle:
        handle.write("loose\n")
    note, error = branches.discard(repo, path, "TA-009-A")
    assert error == "" and names(project) == set()
    command = note.split("(git ")[1].split(" brings")[0].split()
    git(project, *command)
    assert git(project, "show", "yardarm/TA-009-A:loose.py") == "loose"
    assert branches.discard(repo, path, "TA-010-A") == ("", "")


def test_an_entrants_check_command_is_not_the_others(ws, engine, script,
                                                     project, ticket):
    script.add("implement", build("a.py", extra="YARDARM-CHECK: false\n"))
    a, b = begin(engine, project, ticket)
    engine.tick()
    settle(engine)
    assert a.trial["check"] == "false" and project.checks == ""


# -- what does not get one ------------------------------------------------------------
def test_who_cannot_have_one(ws, engine, script, settings, project, ticket):
    def why(each=ticket):
        return engine.trial_problem(project, each)
    assert why() == ""
    settings.git = False
    assert "git is off" in why()
    settings.git = True
    assert "not complete" in why(project.new_ticket("New"))
    assert "manual" in why(project.new_ticket("Doc", kind=model.KIND_DOCS))
    first = designed(project, "First")
    ticket.depends_on = [first.id]
    assert "waits for" in why()
    ticket.depends_on = []
    ticket.column = model.DONE
    assert "Done" in why()
    ticket.column = model.BACKLOG
    branches.open_worktree(project.workspace_dir,
                           project.worktree_dir(ticket.id), ticket.id)
    assert "built already" in why()
    assert "the same" in engine.start_trial(project, first,
                                            [PICKS[0], PICKS[0]])
    assert engine.start_trial(project, first, PICKS) == ""
    assert "already" in why(first)


def test_a_worktree_that_cannot_be_made_leaves_nothing(ws, engine, project,
                                                       ticket, monkeypatch):
    real = branches.open_worktree

    def broken(repo, path, name, **more):
        return ("", "disk full") if name.endswith("-B") \
            else real(repo, path, name, **more)
    monkeypatch.setattr(branches, "open_worktree", broken)
    assert engine.start_trial(project, ticket, PICKS) == "disk full"
    assert names(project) == set() and project.entrants == {}
    assert ticket.trial == {} and ticket.column == model.BACKLOG


def test_old_files_load_and_ids_keep_their_number():
    assert Ticket.from_dict({"id": "TA-003", "trial": 7}).trial == {}
    assert Ticket.from_dict({"id": "TA-003"}).trial == {}
    assert Ticket(id="TA-003-A", title="").number == 3


@pytest.mark.parametrize("text, got", [
    (judge(1, ""), (1, "")), (judge(" 2 ", "r"), (2, "r")),
    (judge(True), None), (judge(0), None), (judge("A"), None),
    ("no", None), ("{}", None), (judge(1.0), None)])
def test_the_judges_answer(text, got):
    assert prompts.parse_judge(text, 2) == got


def test_long_changes_are_cut_evenly():
    text = prompts.judge_prompt("P", "", Ticket(id="T-1", title="t"),
                                [("a" * 99_000, []), ("b", [])])
    assert text.count("aaaa" * 10) and len(text) < 40_000


# -- what else counts them ---------------------------------------------------------------
def test_the_scorecard_and_the_ships_log(ws, engine, script, project, ticket):
    script.add("test", FAIL, PASS, PASS)
    a, b = begin(engine, project, ticket)
    drive(engine, lambda: ticket.column == model.REVIEW)
    everything = [*project.tickets.values(), *project.entrants.values()]
    built = {(r.agent, r.model): (r.passed, r.judged)
             for r in scorecard.rows(everything) if r.stage == "implement"}
    assert built == {("stub", "one"): (0, 1), ("other", "two"): (1, 1)}
    assert shipslog.built(project.tickets.values()) == {ticket.id}
    assert {f.ticket for f in shipslog.gather(project.tickets.values())} <= \
        {ticket.id}


# -- the screens ----------------------------------------------------------------------------
@pytest.fixture
def app(ws, engine, settings, project, ticket):
    out = App(StubScreen(), ws, engine, settings)
    out.views[0].select(out, project)
    out.views.append(TicketView(project, ticket.id))
    return out


def shown(app, project, ticket):
    return "\n".join("".join(text for text, _ in row) for row in
                     ticket_document(app, project, ticket, 90))


def test_starting_one_from_the_menu(app, engine, script, project, ticket,
                                    monkeypatch):
    # Agent, then "(what it builds with now)" or a typed name.
    other = ["stub", *sorted(set(app.settings.profiles)
                             - {"stub"})].index("other")
    said = ScriptedDialogs(monkeypatch, menu=[0, 0, 0, 0, other, 0],
                           confirm=[True])
    app.act("trials")
    assert "first entrant again" in said.messages()[0][2].replace("\n", " ")
    asked = next(e for e in said.seen if e[0] == "confirm")[2]
    assert "twice as much" in asked and "stub and other" in asked
    a, b = trials.sides(project, ticket)
    assert (trials.who(a), trials.who(b)) == ("stub", "other")
    assert "sea trials started" in app.message
    assert "Sea trials" in shown(app, project, ticket)
    # What it cannot do meanwhile.
    for action in ("redesign", "design_field"):
        app.act(action)
        assert "no winner" in app.message
    app._move_to(project, ticket, model.DONE)
    assert ticket.column == model.IN_PROCESS and "no winner" in app.message


def test_seeing_and_choosing(app, engine, script, project, ticket,
                             monkeypatch):
    script.add("implement", build("a.py"), build("b.py"))
    script.add("judge", judge(1))
    a, b = begin(engine, project, ticket)
    drive(engine, lambda: ticket.column == model.REVIEW)
    loser = next(e for e in (a, b) if e.id != ticket.trial["winner"])
    index = [a, b].index(loser)
    said = ScriptedDialogs(monkeypatch, menu=[index, 2, None],
                           confirm=[True])
    app.act("trials")
    assert app.view.name == "file" or "changes.diff" in app.view.path
    app.views.pop()
    app.act("trials")
    assert "in place of what it has now?" in \
        said.seen[-1][2].replace("\n", " ")
    assert ticket.trial["winner"] == loser.id
    text = shown(app, project, ticket)
    assert "You chose it." in text.replace("\n", " ")
    app.act("output")
    rows = said.seen[-1][4] if len(said.seen[-1]) > 4 else said.seen[-1]
    assert "A#1" in str(rows) and "B#1" in str(rows)
    view = ScorecardView(project, False)
    view.count(app)
    assert {r.agent for r in view.card} == {"stub", "other"}


def test_not_offered_says_why_and_calling_off(app, engine, settings, project,
                                              ticket, monkeypatch):
    settings.git = False
    said = ScriptedDialogs(monkeypatch, menu=[2], confirm=[True])
    app.act("trials")
    assert "git is off" in said.messages()[0][2].replace("\n", " ")
    settings.git = True
    assert engine.start_trial(project, ticket, PICKS) == ""
    app.act("trials")
    assert "called off" in app.message and ticket.trial == {}
