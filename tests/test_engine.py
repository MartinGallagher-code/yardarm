# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Martin J. Gallagher
"""The engine, end to end: real runs of a stub agent, real files on disk."""

from __future__ import annotations

import json
import os
import shutil
import time

import pytest

from yardarm import engine as engine_mod
from yardarm import model
from yardarm.engine import Engine, backoff, share_out
from yardarm.store import LOG_ERROR, Project, Workspace

from support import good_design, stub_profile, wait_for


def settle(engine: Engine, timeout: float = 20.0) -> None:
    """Wait until no run is going."""
    wait_for(lambda: not engine.tasks, timeout, "the runs to finish")


def drive(engine: Engine, until, steps: int = 30) -> None:
    """Tick and settle until ``until()`` holds, clearing back-offs."""
    for _ in range(steps):
        if until():
            return
        with engine.lock:
            for project in engine.ws.projects.values():
                for ticket in project.tickets.values():
                    ticket.retry_after = 0.0
            engine.problem_until = 0.0
        engine.tick()
        settle(engine)
    assert until(), "the board never reached the state wanted"


def make(ws: Workspace, name: str = "Todo app",
         requirements: str = "A todo app with lists and due dates.\n"
         ) -> Project:
    with ws.lock:
        return ws.create_project(name, requirements=requirements, git=False)


def started(engine: Engine, project: Project) -> Project:
    engine.start_project(project)
    return project


# ---------------------------------------------------------------------------
# The happy path
# ---------------------------------------------------------------------------

def test_a_ticket_goes_from_backlog_to_review(ws, engine, script):
    project = make(ws)
    ticket = project.new_ticket("Add due dates", "Each todo gets a date.")
    started(engine, project)

    drive(engine, lambda: ticket.column == model.REVIEW)

    assert ticket.design_complete
    assert ticket.design_problems == []
    assert not model.design_problems(ticket.design)
    stages = [run["stage"] for run in ticket.runs]
    assert stages == ["design", "implement", "test"]
    assert [run["outcome"] for run in ticket.runs] == \
        ["complete", "done", "passed"]
    assert ticket.active is None
    # The implement run worked in the project's workspace.
    assert os.path.exists(os.path.join(project.workspace_dir, "built.txt"))
    # The design ran read-only, the build and the test could write.
    calls = script.calls()
    assert [c["stage"] for c in calls] == stages
    assert calls[0]["argv"] == ["--read-only"]
    assert calls[1]["argv"] == ["--write"]
    assert calls[2]["argv"] == ["--write"]
    assert all(c["cwd"] == project.workspace_dir for c in calls)
    # The implement prompt carried the design and the requirements.
    assert "A todo app with lists and due dates." in calls[1]["prompt"]
    assert "YARDARM-RESULT" in calls[1]["prompt"]
    # Everything about the run stayed inside the project's directory.
    run_dir = project.run_dir(ticket.id)
    names = sorted(os.listdir(run_dir))
    assert "01-design.prompt.md" in names
    assert "02-implement.log" in names
    assert "03-test.result.md" in names
    # The agents' summaries became comments.
    authors = [c["author"] for c in ticket.comments]
    assert model.AUTHOR_AGENT in authors
    # And the history says how it travelled.
    columns = [h.get("to") for h in ticket.history if h.get("to")]
    assert columns[-3:] == [model.IN_PROCESS, model.TESTING, model.REVIEW]


def test_review_waits_for_a_person(ws, engine, script):
    project = make(ws)
    ticket = project.new_ticket("Add due dates")
    started(engine, project)
    drive(engine, lambda: ticket.column == model.REVIEW)
    runs = len(ticket.runs)
    for _ in range(3):
        engine.tick()
        settle(engine)
    assert ticket.column == model.REVIEW
    assert len(ticket.runs) == runs
    engine.move_ticket(project, ticket, model.DONE)
    assert ticket.column == model.DONE
    assert ticket.history[-1]["actor"] == model.AUTHOR_HUMAN


def test_tickets_are_saved_and_read_back(ws, engine, script, settings):
    project = make(ws)
    ticket = project.new_ticket("Add due dates", "Each todo gets a date.")
    started(engine, project)
    drive(engine, lambda: ticket.column == model.REVIEW)
    again = Project(project.path).load()
    copy = again.tickets[ticket.id]
    assert copy.to_dict() == ticket.to_dict()
    assert again.state == model.RUNNING
    assert again.requirements.startswith("A todo app")


def test_a_paused_project_starts_nothing(ws, engine, script):
    project = make(ws)
    project.new_ticket("Add due dates")
    engine.tick()
    settle(engine)
    assert script.calls() == []


def test_parallel_limits(ws, engine, script, settings):
    settings.max_parallel = 4
    settings.project_parallel = 2
    project = make(ws)
    for n in range(4):
        project.new_ticket(f"Ticket {n}")
    script.add("design", *[{"final": json.dumps(good_design()), "sleep": 1}
                           for _ in range(4)])
    started(engine, project)
    engine.tick()
    assert len(engine.tasks_for(project)) == 2
    project.parallel = 3
    engine.tick()
    assert len(engine.tasks_for(project)) == 3
    settings.max_parallel = 3
    other = make(ws, "Other")
    other.new_ticket("Something")
    started(engine, other)
    engine.tick()
    assert engine.tasks_for(other) == []
    assert engine.status() == "Agents 3/3"
    settle(engine)


def test_high_priority_goes_first(ws, engine, script, settings):
    settings.project_parallel = 1
    project = make(ws)
    low = project.new_ticket("Low one", priority="low")
    high = project.new_ticket("High one", priority="high")
    started(engine, project)
    engine.tick()
    assert engine.task_for(project, high.id) is not None
    assert engine.task_for(project, low.id) is None
    settle(engine)


# ---------------------------------------------------------------------------
# The design document
# ---------------------------------------------------------------------------

def test_a_thin_design_is_sent_back_then_blocked(ws, engine, script,
                                                 settings):
    settings.design_attempts = 2
    thin = {"summary": "Too short.", "goals": ["one"]}
    script.add("design", json.dumps(thin), json.dumps(thin))
    project = make(ws)
    ticket = project.new_ticket("Add due dates")
    started(engine, project)

    engine.tick()
    settle(engine)
    assert ticket.design_status == model.DESIGN_PENDING
    assert ticket.design_attempts == 1
    assert ticket.design_problems
    assert ticket.column == model.BACKLOG
    assert ticket.runs[-1]["outcome"] == "short"

    engine.tick()
    settle(engine)
    # The second try was told what fell short.
    prompt = script.calls()[1]["prompt"]
    assert "What still falls short" in prompt
    assert "Too short." in prompt
    assert ticket.column == model.BLOCKED
    assert "still incomplete" in ticket.comments[-1]["text"]


def test_design_fields_are_merged_over_attempts(ws, engine, script):
    first = good_design()
    first["risks"] = []
    second = {"risks": good_design()["risks"]}
    script.add("design", json.dumps(first), json.dumps(second))
    project = make(ws)
    ticket = project.new_ticket("Add due dates")
    started(engine, project)
    drive(engine, lambda: ticket.design_complete)
    assert ticket.design["summary"] == first["summary"]
    assert ticket.design["risks"] == second["risks"]
    assert ticket.column == model.BACKLOG


def test_a_design_question_blocks_the_ticket(ws, engine, script):
    answer = dict(good_design(), blocking_question="SQLite or Postgres?")
    script.add("design", json.dumps(answer))
    project = make(ws)
    ticket = project.new_ticket("Add storage")
    started(engine, project)
    engine.tick()
    settle(engine)
    assert ticket.column == model.BLOCKED
    assert "SQLite or Postgres?" in ticket.comments[-1]["text"]


def test_a_design_with_no_json_counts_as_short(ws, engine, script):
    script.add("design", "I could not decide.")
    project = make(ws)
    ticket = project.new_ticket("Add storage")
    started(engine, project)
    engine.tick()
    settle(engine)
    assert ticket.design_attempts == 1
    assert ticket.runs[-1]["outcome"] == "failed"


def test_redesign_and_editing_a_field(ws, engine, script):
    project = make(ws)
    ticket = project.new_ticket("Add due dates")
    started(engine, project)
    drive(engine, lambda: ticket.design_complete)
    engine.pause_project(project, stop_running=True)
    problems = engine.set_design_field(project, ticket, "goals", "- one")
    assert problems and not ticket.design_complete
    assert ticket.design["goals"] == ["one"]
    problems = engine.set_design_field(
        project, ticket, "goals", "\n".join(good_design()["goals"]))
    assert problems == [] and ticket.design_complete
    engine.redesign(project, ticket)
    assert not ticket.design_complete
    assert ticket.design_problems


# ---------------------------------------------------------------------------
# Building and testing
# ---------------------------------------------------------------------------

def test_an_agent_that_needs_help_blocks(ws, engine, script):
    script.add("implement", "Looked around.\nYARDARM-RESULT: BLOCKED: "
                            "which payment provider?")
    project = make(ws)
    ticket = project.new_ticket("Take payments")
    started(engine, project)
    drive(engine, lambda: ticket.column == model.BLOCKED)
    # The reason leads, so the board can show it in one line.
    assert ticket.comments[-1]["text"].startswith(
        "Blocked: which payment provider?")
    assert "Looked around." in ticket.comments[-1]["text"]
    assert ticket.runs[-1]["outcome"] == "blocked"


def test_a_failed_test_goes_back_to_in_process(ws, engine, script):
    script.add("test", "Checked.\nYARDARM-RESULT: FAIL: the date is wrong")
    project = make(ws)
    ticket = project.new_ticket("Add due dates")
    started(engine, project)
    drive(engine, lambda: ticket.attempts == 1)
    assert ticket.column == model.IN_PROCESS
    assert "the date is wrong" in ticket.comments[-1]["text"]
    drive(engine, lambda: ticket.column == model.REVIEW)
    stages = [run["stage"] for run in ticket.runs]
    assert stages == ["design", "implement", "test", "implement", "test"]
    # The second build was told why the first failed.
    implement_prompts = [c["prompt"] for c in script.calls()
                         if c["stage"] == "implement"]
    assert "the date is wrong" in implement_prompts[1]


def test_failing_runs_back_off_then_block(ws, engine, script, settings):
    settings.max_attempts = 2
    crash = {"final": "boom", "exit": 3, "no_file": True}
    script.add("implement", crash, crash)
    project = make(ws)
    ticket = project.new_ticket("Add due dates")
    started(engine, project)
    drive(engine, lambda: ticket.attempts == 1)
    assert ticket.column == model.IN_PROCESS
    assert ticket.retry_after > time.time()
    # Backing off: the next tick leaves it alone.
    engine.tick()
    assert engine.task_for(project, ticket.id) is None
    drive(engine, lambda: ticket.column == model.BLOCKED)
    assert ticket.attempts == 2
    assert "exit" in ticket.comments[-1]["text"].lower() or \
        "boom" in ticket.comments[-1]["text"]


def test_a_clean_exit_without_a_verdict_counts_as_done(ws, engine, script):
    script.add("implement", "Did it, forgot the line.")
    project = make(ws)
    ticket = project.new_ticket("Add due dates")
    started(engine, project)
    drive(engine, lambda: ticket.column == model.TESTING)


def test_backoff_grows_and_stops_growing():
    assert backoff(1) == 30
    assert backoff(2) == 60
    assert backoff(10) == 600


def test_a_missing_agent_holds_everything(ws, engine, script, settings):
    from yardarm.config import AgentProfile
    settings.profiles["ghost"] = AgentProfile(
        "ghost", "yardarm-no-such-agent-here {mode_args}")
    settings.agent = "ghost"
    project = make(ws)
    ticket = project.new_ticket("Add due dates")
    started(engine, project)
    engine.tick()
    settle(engine)
    assert "ghost could not start" in engine.status()
    assert ticket.column == model.BACKLOG
    assert ticket.attempts == 0
    assert ticket.runs[-1]["outcome"] == "could not start"
    assert any(line.kind == LOG_ERROR for line in project.log_snapshot())
    engine.tick()
    assert engine.tasks == {}


def test_a_project_can_use_its_own_agent(ws, engine, script, settings):
    settings.profiles["other"] = stub_profile("other")
    settings.agent = "codex"
    project = make(ws)
    project.agent = "other"
    ticket = project.new_ticket("Add due dates")
    started(engine, project)
    engine.tick()
    assert engine.task_for(project, ticket.id).agent == "other"
    settle(engine)


needs_git = pytest.mark.skipif(shutil.which("git") is None,
                               reason="git not installed")


def _git(directory: str, *args: str) -> str:
    import subprocess
    return subprocess.run(["git", *args], cwd=directory, capture_output=True,
                          text=True).stdout


def git_project(ws, settings):
    settings.git = True
    with ws.lock:
        return ws.create_project("Todo", git=True)


@needs_git
def test_a_passing_ticket_is_committed_on_its_own_branch(ws, engine, script,
                                                         settings):
    project = git_project(ws, settings)
    ticket = project.new_ticket("Add due dates")
    started(engine, project)
    drive(engine, lambda: ticket.column == model.REVIEW)
    log = _git(project.workspace_dir, "log", "--format=%s",
               f"yardarm/{ticket.id}")
    assert f"{ticket.id}: Add due dates" in log
    # Nothing reaches the workspace's branch until a person says Done.
    main = _git(project.workspace_dir, "log", "--format=%s", "HEAD")
    assert ticket.id not in main
    assert not os.path.exists(os.path.join(project.workspace_dir,
                                           "built.txt"))
    builds = [c for c in script.calls() if c["stage"] in ("implement",
                                                          "test")]
    assert builds and all(c["cwd"] == project.worktree_dir(ticket.id)
                          for c in builds)


@needs_git
def test_the_conventions_reach_every_run_as_the_ticket_has_them(
        ws, engine, script, settings):
    """AGENTS.md is read from the ticket's worktree, so a change the build
    makes to it reaches the tester (DB-023)."""
    project = git_project(ws, settings)
    ticket = project.new_ticket("Add due dates")
    script.add("implement", {
        "final": "Built it.\nYARDARM-RESULT: DONE",
        "write": {"AGENTS.md": "# Todo: conventions\n\n## Test and lint\n"
                  "Run `python -m pytest -q`.\n"}})
    started(engine, project)
    drive(engine, lambda: ticket.column == model.REVIEW)
    calls = {c["stage"]: c["prompt"] for c in script.calls()}
    assert "# The project's conventions (AGENTS.md)" in calls["design"]
    assert "## Done means" in calls["design"]          # the template
    assert "update that section of AGENTS.md" in calls["implement"]
    assert "Run `python -m pytest -q`." in calls["test"]
    assert "## Done means" not in calls["test"]
    # The workspace keeps its own until a person says Done.
    assert "## Done means" in project.conventions()


@needs_git
def test_tickets_at_once_work_apart(ws, engine, script, settings):
    script.add("implement",
               {"final": "YARDARM-RESULT: DONE", "write": {"a.txt": "a\n"},
                "sleep": 1},
               {"final": "YARDARM-RESULT: DONE", "write": {"b.txt": "b\n"},
                "sleep": 1})
    project = git_project(ws, settings)
    first = project.new_ticket("First")
    second = project.new_ticket("Second")
    started(engine, project)
    drive(engine, lambda: first.column == model.REVIEW
          and second.column == model.REVIEW)
    for ticket in (first, second):
        files = _git(project.workspace_dir, "ls-tree", "-r", "--name-only",
                     f"yardarm/{ticket.id}").split()
        # Each branch holds one ticket's file, never the other's.
        assert len([f for f in files if f in ("a.txt", "b.txt")]) == 1


@needs_git
def test_done_merges_the_branch_and_tidies_up(ws, engine, script, settings):
    project = git_project(ws, settings)
    ticket = project.new_ticket("Add due dates")
    started(engine, project)
    drive(engine, lambda: ticket.column == model.REVIEW)
    engine.pause_project(project, stop_running=True)
    engine.move_ticket(project, ticket, model.DONE)
    assert ticket.column == model.DONE
    assert os.path.exists(os.path.join(project.workspace_dir, "built.txt"))
    assert f"{ticket.id}: Add due dates" in _git(
        project.workspace_dir, "log", "--format=%s", "HEAD")
    assert not os.path.exists(project.worktree_dir(ticket.id))
    assert not _git(project.workspace_dir, "branch", "--list",
                    f"yardarm/{ticket.id}").strip()


@needs_git
def test_done_keeps_what_the_worktree_held_uncommitted(ws, engine, script,
                                                       settings):
    """DB-054: a person's own edits in the worktree are not merged, since
    nothing tested them, and not lost either."""
    project = git_project(ws, settings)
    ticket = project.new_ticket("Add due dates")
    started(engine, project)
    drive(engine, lambda: ticket.column == model.REVIEW)
    engine.pause_project(project, stop_running=True)
    repo, tree = project.workspace_dir, project.worktree_dir(ticket.id)
    # git status hides new files from a person who asked it to.
    _git(repo, "config", "status.showUntrackedFiles", "no")
    with open(os.path.join(tree, "built.txt"), "a") as f:
        f.write("mine\n")
    os.makedirs(os.path.join(tree, "notes"))
    with open(os.path.join(tree, "notes", "new.txt"), "w") as f:
        f.write("new\n")
    engine.move_ticket(project, ticket, model.DONE)
    assert ticket.column == model.DONE
    assert not os.path.exists(tree)
    assert not os.path.exists(os.path.join(repo, "notes"))
    with open(os.path.join(repo, "built.txt")) as f:
        assert "mine" not in f.read()
    kept = f"yardarm-kept/{ticket.id}"
    assert "mine" in _git(repo, "show", f"{kept}:built.txt")
    assert _git(repo, "show", f"{kept}:notes/new.txt") == "new\n"
    assert any(kept in c["text"] for c in ticket.comments)
    # It outlives the tidying, which clears merged ticket branches.
    engine.recover()
    assert _git(repo, "branch", "--list", kept).strip()


@needs_git
def test_done_before_testing_keeps_all_the_work(ws, settings, script):
    from yardarm import branches
    project = git_project(ws, settings)
    engine = Engine(ws, settings)
    ticket = project.new_ticket("Half built")
    repo, tree = project.workspace_dir, project.worktree_dir(ticket.id)
    for n, name in enumerate(("", "-2")):
        assert branches.open_worktree(repo, tree, ticket.id)[0]
        with open(os.path.join(tree, "half.txt"), "w") as f:
            f.write(f"half {n}\n")
        engine.move_ticket(project, ticket, model.DONE)
        assert ticket.column == model.DONE
        assert not os.path.exists(os.path.join(repo, "half.txt"))
        # A second time gets a branch of its own.
        assert _git(repo, "show", f"yardarm-kept/{ticket.id}{name}:half.txt"
                    ) == f"half {n}\n"
        engine.move_ticket(project, ticket, model.BLOCKED)


@needs_git
def test_uncommitted_work_that_cannot_be_kept_stops_the_merge(
        ws, settings, script, monkeypatch):
    from yardarm import branches
    project = git_project(ws, settings)
    engine = Engine(ws, settings)
    ticket = project.new_ticket("Half built")
    repo, tree = project.workspace_dir, project.worktree_dir(ticket.id)
    assert branches.open_worktree(repo, tree, ticket.id)[0]
    with open(os.path.join(tree, "half.txt"), "w") as f:
        f.write("half\n")
    real = branches._git

    def broken(directory, *args):
        if args[0] == "commit-tree":
            args = ("commit-tree", "no-such-tree")
        return real(directory, *args)

    monkeypatch.setattr(branches, "_git", broken)
    engine.move_ticket(project, ticket, model.DONE)
    assert ticket.column == model.IN_PROCESS
    assert "could not be kept" in ticket.comments[-1]["text"]
    assert os.path.exists(os.path.join(tree, "half.txt"))
    # Nor does the tidying remove it, should the ticket be Done.
    with ws.lock:
        project.move(ticket, model.DONE, model.AUTHOR_HUMAN)
    engine.recover()
    assert os.path.exists(os.path.join(tree, "half.txt"))
    monkeypatch.undo()
    engine.recover()
    assert not os.path.exists(tree)
    assert _git(repo, "show", f"yardarm-kept/{ticket.id}:half.txt") == \
        "half\n"


@needs_git
def test_a_failed_merge_leaves_no_kept_branch(ws, settings, script):
    from yardarm import branches
    project = git_project(ws, settings)
    ticket = project.new_ticket("Clash")
    repo, tree = project.workspace_dir, project.worktree_dir(ticket.id)
    assert branches.open_worktree(repo, tree, ticket.id)[0]
    for where, text in ((tree, "theirs"), (repo, "ours")):
        with open(os.path.join(where, "same.txt"), "w") as f:
            f.write(text + "\n")
        branches.commit_ticket(where, text)
    with open(os.path.join(tree, "more.txt"), "w") as f:
        f.write("more\n")
    merged, note, kept = branches.merge_ticket(repo, tree, ticket.id, "m")
    assert (merged, kept) == (False, "") and "same.txt" in note
    assert os.path.exists(os.path.join(tree, "more.txt"))
    assert not _git(repo, "branch", "--list", "yardarm-kept/*").strip()


@needs_git
def test_a_rejected_ticket_leaves_the_workspace_alone(ws, engine, script,
                                                      settings):
    project = git_project(ws, settings)
    ticket = project.new_ticket("Add due dates")
    started(engine, project)
    drive(engine, lambda: ticket.column == model.REVIEW)
    engine.pause_project(project, stop_running=True)
    engine.move_ticket(project, ticket, model.BLOCKED)
    assert not os.path.exists(os.path.join(project.workspace_dir,
                                           "built.txt"))
    assert os.path.exists(os.path.join(project.worktree_dir(ticket.id),
                                       "built.txt"))


@needs_git
def test_a_merge_conflict_sends_the_ticket_back(ws, engine, script,
                                                settings):
    script.add("implement",
               {"final": "YARDARM-RESULT: DONE",
                "write": {"same.txt": "first\n"}},
               {"final": "YARDARM-RESULT: DONE",
                "write": {"same.txt": "second\n"}})
    project = git_project(ws, settings)
    first = project.new_ticket("First")
    second = project.new_ticket("Second")
    started(engine, project)
    drive(engine, lambda: first.column == model.REVIEW
          and second.column == model.REVIEW)
    engine.pause_project(project, stop_running=True)
    engine.move_ticket(project, first, model.DONE)
    assert first.column == model.DONE
    engine.move_ticket(project, second, model.DONE)
    assert second.column == model.IN_PROCESS
    assert "Could not merge" in second.comments[-1]["text"]
    assert not _git(project.workspace_dir, "status", "--porcelain").strip()
    # Back at work, the branch is brought up to date and the agent is told.
    script.add("implement", {"final": "YARDARM-RESULT: DONE",
                             "write": {"same.txt": "both\n"}})
    engine.start_project(project)
    drive(engine, lambda: second.column == model.REVIEW)
    assert any("conflict markers" in c["text"] for c in second.comments)
    engine.pause_project(project, stop_running=True)
    engine.move_ticket(project, second, model.DONE)
    assert second.column == model.DONE
    with open(os.path.join(project.workspace_dir, "same.txt")) as handle:
        assert handle.read() == "both\n"


# ---------------------------------------------------------------------------
# What a person does
# ---------------------------------------------------------------------------

def test_pause_can_stop_the_running_work(ws, engine, script):
    script.add("design", {"final": json.dumps(good_design()), "sleep": 30})
    project = make(ws)
    ticket = project.new_ticket("Add due dates")
    started(engine, project)
    engine.tick()
    wait_for(lambda: os.path.exists(script.path + ".calls"),
             what="the run to start")
    stopped = engine.pause_project(project, stop_running=True)
    assert stopped == 1
    settle(engine)
    assert ticket.runs[-1]["outcome"] == "stopped"
    assert ticket.active is None
    assert ticket.column == model.BACKLOG
    assert project.state == model.PAUSED
    engine.tick()
    assert engine.tasks == {}


def test_pause_can_let_the_work_finish(ws, engine, script):
    script.add("design", {"final": json.dumps(good_design()), "sleep": 1})
    project = make(ws)
    ticket = project.new_ticket("Add due dates")
    started(engine, project)
    engine.tick()
    assert engine.pause_project(project, stop_running=False) == 0
    settle(engine)
    assert ticket.design_complete
    engine.tick()
    assert engine.tasks == {}


def test_moving_a_ticket_stops_its_run(ws, engine, script):
    script.add("design", {"final": json.dumps(good_design()), "sleep": 30})
    project = make(ws)
    ticket = project.new_ticket("Add due dates")
    started(engine, project)
    engine.tick()
    engine.pause_project(project, stop_running=False)
    engine.move_ticket(project, ticket, model.BLOCKED)
    settle(engine)
    assert ticket.column == model.BLOCKED
    assert ticket.runs[-1]["outcome"] == "stopped"


def test_restart_clears_counts_and_starts(ws, engine, script):
    project = make(ws)
    ticket = project.new_ticket("Add due dates")
    ticket.attempts = 2
    ticket.retry_after = time.time() + 999
    ticket.active = {"stage": "design", "run": 1}
    ticket.runs.append({"n": 1, "stage": "design", "ended": None,
                        "outcome": "running"})
    project.save_ticket(ticket)
    engine.restart_project(project)
    fresh = project.tickets[ticket.id]
    assert fresh.attempts == 0
    assert fresh.retry_after == 0.0
    assert fresh.active is None
    assert fresh.runs[-1]["outcome"] == "stopped"
    assert project.state == model.RUNNING
    engine.tick()
    assert engine.task_for(project, ticket.id) is not None
    settle(engine)


def test_recover_clears_runs_a_crash_left(ws, settings, script):
    with ws.lock:
        project = ws.create_project("Todo", git=False)
    ticket = project.new_ticket("Add due dates")
    ticket.active = {"stage": "implement", "run": 1}
    ticket.runs.append({"n": 1, "stage": "implement", "ended": None,
                        "outcome": "running"})
    project.save_ticket(ticket)
    eng = Engine(ws, settings)
    eng.recover()
    assert ticket.active is None
    assert ticket.runs[-1]["outcome"] == "interrupted"


def test_plan_adds_tickets_once(ws, engine, script):
    project = make(ws)
    project.new_ticket("Write the first feature")
    assert engine.plan(project)
    assert engine.planning(project)
    assert not engine.plan(project)
    settle(engine)
    titles = sorted(t.title for t in project.tickets.values())
    assert titles == ["Set up the project skeleton",
                      "Write the first feature"]
    planned = [t for t in project.tickets.values()
               if t.title == "Set up the project skeleton"][0]
    assert planned.priority == "high"
    assert planned.column == model.BACKLOG
    assert script.calls()[0]["argv"] == ["--read-only"]


def test_plan_that_says_nothing(ws, engine, script):
    script.add("plan", "No idea.")
    project = make(ws)
    engine.plan(project)
    settle(engine)
    assert project.tickets == {}
    assert "produced nothing" in project.log_snapshot()[-1].text


# ---------------------------------------------------------------------------
# Questions before planning (DB-024)
# ---------------------------------------------------------------------------

QUESTIONS = [
    {"question": "Should a due date carry a time as well?",
     "why": "Times need a time zone and a different picker."},
    {"question": "Can a todo belong to more than one list?",
     "why": "It decides whether lists are tags or folders."},
]


def test_questions_wait_for_the_owner_then_planning_reads_the_answers(
        ws, engine, script, settings):
    settings.questions = True
    script.add("questions", {"final": "Two things are open.\n"
                             + json.dumps({"questions": QUESTIONS})})
    project = make(ws)
    assert engine.plan(project)
    assert engine.planning(project)
    assert not engine.plan(project)          # the questions count as going
    settle(engine)
    assert [c["stage"] for c in script.calls()] == ["questions"]
    assert script.calls()[0]["argv"] == ["--read-only"]
    prompt = script.calls()[0]["prompt"]
    assert "A todo app with lists and due dates." in prompt
    assert "25 is the ceiling, not a target" in prompt
    assert project.questions() == QUESTIONS
    assert project.questions_asked() > 0
    assert not engine.planning(project) and project.tickets == {}
    log = [line.text for line in project.log_snapshot()]
    assert "2 questions about the requirements before planning: P on the " \
           "project answers them" in log
    # The owner answers one and skips the other.
    assert engine.answer(project, [(QUESTIONS[0]["question"], "Dates only."),
                                   (QUESTIONS[1]["question"], " ")])
    assert project.questions() == []
    assert "## Decisions" in project.requirements
    assert "- **Should a due date carry a time as well?** Dates only." \
        in project.requirements
    assert "more than one list" not in project.requirements
    settle(engine)
    plan = script.calls()[-1]
    assert plan["stage"] == "plan"
    assert "Dates only." in plan["prompt"]
    assert "holds the owner's answers" in plan["prompt"]
    assert len(project.tickets) == 2
    log = [line.text for line in project.log_snapshot()]
    assert "1 answer added to the requirements, under Decisions" in log


def test_nothing_to_ask_goes_straight_to_planning(ws, engine, script,
                                                  settings):
    settings.questions = True
    project = make(ws)
    engine.plan(project)
    settle(engine)
    assert [c["stage"] for c in script.calls()] == ["questions", "plan"]
    assert len(project.tickets) == 2 and project.questions() == []
    log = [line.text for line in project.log_snapshot()]
    assert "Nothing to ask about the requirements; planning goes ahead" \
        in log
    assert "## Decisions" not in project.requirements


def test_a_questions_run_with_no_answer_does_not_stop_planning(
        ws, engine, script, settings):
    settings.questions = True
    script.add("questions", "I read it all.")
    project = make(ws)
    engine.plan(project)
    settle(engine)
    assert [c["stage"] for c in script.calls()] == ["questions", "plan"]
    log = [line.text for line in project.log_snapshot()]
    assert any(text.startswith("No questions came back (the answer held "
                               "no questions)") for text in log)


def test_the_questions_can_be_turned_off_or_left_unanswered(
        ws, engine, script, settings):
    project = make(ws)
    engine.plan(project)                     # questions = no (the default
    settle(engine)                           # here, as in 0.9.0)
    assert [c["stage"] for c in script.calls()] == ["plan"]
    settings.questions = True
    script.add("questions", json.dumps({"questions": QUESTIONS}))
    engine.plan(project)
    settle(engine)
    assert engine.answer(project, [])        # plan without answering
    settle(engine)
    assert [c["stage"] for c in script.calls()] == ["plan", "questions",
                                                    "plan"]
    assert "## Decisions" not in project.requirements
    log = [line.text for line in project.log_snapshot()]
    assert "Planning without answering the questions" in log


def test_shutdown_stops_runs(ws, settings, script):
    script.add("design", {"final": "x", "sleep": 30})
    eng = Engine(ws, settings)
    with ws.lock:
        project = ws.create_project("Todo", git=False)
    ticket = project.new_ticket("Add due dates")
    eng.start()
    eng.start_project(project)
    wait_for(lambda: eng.tasks, what="a run")
    eng.shutdown(grace=10)
    assert eng.tasks == {}
    assert ticket.runs[-1]["outcome"] == "stopped"


def test_edit_and_priority(ws, engine, script):
    project = make(ws)
    ticket = project.new_ticket("Add due dates")
    engine.edit_ticket(project, ticket, " New title ", "New words", "high")
    assert (ticket.title, ticket.description, ticket.priority) == \
        ("New title", "New words", "high")
    engine.set_priority(project, ticket, "low")
    assert ticket.priority == "low"
    engine.set_priority(project, ticket, "nonsense")
    assert ticket.priority == "low"


# ---------------------------------------------------------------------------
# The manual
# ---------------------------------------------------------------------------

def _manual_project(ws, engine, settings, git=False):
    from yardarm import manual
    settings.git = git
    with ws.lock:
        project = ws.create_project("Todo", git=git)
    if git:
        # Something to describe, merged before the manual starts.
        with open(os.path.join(project.workspace_dir, "todo.py"), "w") as f:
            f.write("print('todo')\n")
    engine.start_manual(project, "Martin", manual.MOTIFS[0])
    # These are about a full book, with its cover, whatever the stub's
    # program amounts to; the sizes are test_manualsizes.py's (DB-052).
    engine.program_lines = lambda directory: 100_000
    book = manual.load_book(project.manual_dir)
    book["size"] = "book"
    manual._write_json(os.path.join(project.manual_dir, "book.json"), book)
    with ws.lock:
        engine._cover_ticket(project, manual.MOTIFS[0])
    # How the program the manual shows (test_manual.TODO_PROGRAM) runs.
    from test_manual import todo_run_command
    project.run_override = todo_run_command()
    return project


def test_a_docs_ticket_skips_the_design_and_must_pass_the_check(
        ws, engine, script, settings):
    from test_manual import good_files
    project = _manual_project(ws, engine, settings)
    ticket, cover = sorted(project.tickets.values(), key=lambda t: t.id)
    assert ticket.is_docs and "first edition" in ticket.title
    assert cover.is_docs and cover.title.startswith("Manual: draw the cover")
    # One run writes it, as a follow-up docs ticket is written (the whole
    # manual's three steps are below).
    ticket.whole_manual = False
    with ws.lock:
        project.move(cover, model.BLOCKED, model.AUTHOR_HUMAN)
    # The first go leaves the manual short of its check: back it comes.
    script.add("implement", {"final": "YARDARM-RESULT: DONE"},
               {"final": "YARDARM-RESULT: DONE", "write": good_files()})
    started(engine, project)
    drive(engine, lambda: ticket.column == model.IN_PROCESS
          and ticket.attempts == 1)
    assert "manual's check does not" in ticket.comments[-1]["text"]
    drive(engine, lambda: ticket.column == model.REVIEW)
    stages = [c["stage"] for c in script.calls()]
    assert "design" not in stages
    prompt = script.calls()[0]["prompt"]
    assert "technical author" in prompt and "[]{.ix" in prompt


def test_a_manual_that_says_what_the_program_does_not_goes_back(
        ws, engine, script, settings):
    """The commands the manual shows are tried on the program after the
    reviewer passes it (DB-025)."""
    from test_manual import good_files
    project = _manual_project(ws, engine, settings)
    ticket, cover = sorted(project.tickets.values(), key=lambda t: t.id)
    ticket.whole_manual = False                  # one writer, as before
    with ws.lock:
        project.move(cover, model.BLOCKED, model.AUTHOR_HUMAN)
    wrong = dict(good_files())
    wrong["manual/chapters/02-commands.md"] += (
        "\n```bash\ntodo add milk --colour red\n```\n")
    script.add("implement", {"final": "YARDARM-RESULT: DONE", "write": wrong},
               {"final": "YARDARM-RESULT: DONE", "write": good_files()})
    started(engine, project)
    drive(engine, lambda: ticket.column == model.IN_PROCESS
          and ticket.attempts == 1)
    text = ticket.comments[-1]["text"]
    assert "the reviewer passed it, but the manual's check does not" in text
    assert "`todo add milk --colour red` uses --colour, which `" in text
    drive(engine, lambda: ticket.column == model.REVIEW)


def _whole_manual(ws, engine, settings):
    project = _manual_project(ws, engine, settings)
    ticket, cover = sorted(project.tickets.values(), key=lambda t: t.id)
    with ws.lock:
        project.move(cover, model.BLOCKED, model.AUTHOR_HUMAN)
    assert ticket.whole_manual
    return project, ticket


def test_a_whole_manual_is_outlined_written_side_by_side_then_edited(
        ws, engine, script, settings):
    """DB-026: an outline, a writer for each chapter side by side, one
    editor, then the review as ever; review feedback goes to the editor."""
    from yardarm import manual
    settings.fan_out = 3
    settings.max_parallel = 3
    project, ticket = _whole_manual(ws, engine, settings)
    script.add("test", {"final": "The glossary misses 'list'.\n"
                                 "YARDARM-RESULT: FAIL: the glossary misses "
                                 "'list'"})
    started(engine, project)
    drive(engine, lambda: ticket.column == model.REVIEW)
    stages = [c["stage"] for c in script.calls()]
    assert stages == ["outline", "chapter", "chapter", "chapter", "edit",
                      "test", "edit", "test"]
    calls = script.calls()
    assert calls[0]["argv"] == ["--read-only"]
    assert "plan the whole book" in calls[0]["prompt"]
    # Each writer has its own chapter, and the whole outline.
    writers = [c["prompt"] for c in calls if c["stage"] == "chapter"]
    for name in ("01-first-steps", "02-commands", "03-glossary"):
        mine = [p for p in writers if f"Write `manual/chapters/{name}.md`"
                in p]
        assert len(mine) == 1
        assert f"chapters/{name}.md: " in mine[0] and "<- yours" in mine[0]
        assert "Ann keeps her shopping in todo." in mine[0]
    assert all(c["argv"] == ["--write"] for c in calls
               if c["stage"] in ("chapter", "edit"))
    # yardarm listed the outline in book.json.
    book = manual.load_book(project.manual_dir)
    assert [p["chapters"] for p in book["parts"]] == [
        ["chapters/01-first-steps.md"],
        ["chapters/02-commands.md", "chapters/03-glossary.md"]]
    assert ticket.chapters_done == [c["file"] for c in
                                    model.outline_chapters(ticket.outline)]
    writing = [r for r in ticket.runs if r["stage"] == "chapter"]
    assert [r["part"] for r in writing] == [1, 2, 3]
    log = "\n".join(line.text for line in project.log_snapshot())
    assert "Writing chapters started with stub (runs 2-4, 3 writers side " \
        "by side)" in log
    assert "3 chapters written: " in log and "; the editor is next" in log
    # The second editor read the review's feedback; the outline stood.
    edits = [c["prompt"] for c in calls if c["stage"] == "edit"]
    assert "Make it one book" in edits[0]
    assert "the glossary misses 'list'" in edits[1]
    assert [h["why"] for h in ticket.history
            if h.get("to") == model.TESTING][-1] == "edited by stub"
    assert "Outline: 3 chapters in 2 parts." in ticket.comments[0]["text"]


def test_a_failing_chapter_is_written_again_alone(ws, engine, script,
                                                  settings):
    settings.fan_out = 3
    settings.max_parallel = 3
    project, ticket = _whole_manual(ws, engine, settings)
    script.match("chapter", "Write `manual/chapters/02-commands.md`",
                 {"final": "I lost my place.", "exit": 1})
    started(engine, project)
    drive(engine, lambda: ticket.column == model.BLOCKED)
    writers = [c["prompt"] for c in script.calls() if c["stage"] == "chapter"]
    assert len(writers) == 3 + 1 + 1            # max_attempts is 3
    assert all("chapters/02-commands.md`, whole" in p for p in writers[3:])
    assert ticket.chapters_done == ["chapters/01-first-steps.md",
                                    "chapters/03-glossary.md"]
    failed = [c["text"] for c in ticket.comments if "failed" in c["text"]]
    assert "chapters/02-commands.md (run 3): " in failed[0]
    assert "only that chapter is written again" in failed[0]


def test_one_writer_at_a_time_and_follow_ups_stay_one_run(ws, engine, script,
                                                          settings):
    project, ticket = _whole_manual(ws, engine, settings)    # fan_out 1
    started(engine, project)
    drive(engine, lambda: ticket.column == model.REVIEW)
    stages = [c["stage"] for c in script.calls()]
    assert stages == ["outline", "chapter", "chapter", "chapter", "edit",
                      "test"]
    log = "\n".join(line.text for line in project.log_snapshot())
    assert "1 chapter written: chapters/01-first-steps.md; 2 to go" in log
    again = engine.refresh_manual(project)
    assert again.whole_manual
    small = project.new_ticket("Manual: cover dates", kind=model.KIND_DOCS)
    assert not small.whole_manual
    assert Engine.stage_for(small) == model.STAGE_IMPLEMENT


def test_an_outline_with_no_chapters_fails_the_run(ws, engine, script,
                                                   settings):
    project, ticket = _whole_manual(ws, engine, settings)
    script.add("outline", "A book about todo.")
    started(engine, project)
    drive(engine, lambda: ticket.attempts == 1)
    assert ticket.outline == {}
    assert "the answer held no outline" in ticket.comments[-1]["text"]
    assert Engine.stage_for(ticket) == model.STAGE_OUTLINE


@needs_git
def test_merged_work_leaves_one_docs_ticket_behind(ws, engine, script,
                                                   settings):
    project = _manual_project(ws, engine, settings, git=True)
    started_with = list(project.tickets.values())
    with ws.lock:
        for ticket in started_with:
            project.move(ticket, model.BLOCKED, model.AUTHOR_HUMAN)
    first = project.new_ticket("Add due dates")
    second = project.new_ticket("Add lists")
    script.add("implement",
               {"final": "YARDARM-RESULT: DONE", "write": {"a.py": "a\n"}},
               {"final": "YARDARM-RESULT: DONE", "write": {"b.py": "b\n"}})
    started(engine, project)
    drive(engine, lambda: first.column == model.REVIEW
          and second.column == model.REVIEW)
    engine.pause_project(project, stop_running=True)
    engine.move_ticket(project, first, model.DONE)
    engine.move_ticket(project, second, model.DONE)
    # The workspace moved on with the first, so the second is re-tested
    # first -- before the follow-up gets a run, as Testing goes first.
    assert second.column == model.TESTING
    project.parallel = 1
    engine.start_project(project)
    drive(engine, lambda: second.column == model.DONE)
    follow = [t for t in project.tickets.values()
              if t.is_docs and t not in started_with]
    assert len(follow) == 1
    assert first.id in follow[0].description
    assert second.id in follow[0].description
    assert "a.py" in follow[0].description
    # Each merged ticket's criteria, under its own heading (DB-027).
    assert [e["ticket"] for e in follow[0].checklist] == [first.id,
                                                          second.id]
    assert all(e["criteria"] for e in follow[0].checklist)


def test_a_follow_up_waits_for_the_first_edition(ws, engine, script,
                                                 settings):
    """DB-063: there is no manual to bring up to date before it."""
    from yardarm.engine import FOLLOW_UP_TITLE
    project = _manual_project(ws, engine, settings)
    [edition] = [t for t in project.tickets.values()
                 if t.title == "Manual: write the first edition"]
    first = project.new_ticket("Add due dates")
    second = project.new_ticket("Add lists")
    with ws.lock:
        for ticket in (first, second):
            project.move(ticket, model.DONE, model.AUTHOR_HUMAN)
        project.move(edition, model.REVIEW, model.AUTHOR_HUMAN)
        engine._follow_up(project, first)
        [follow] = [t for t in project.tickets.values()
                    if t.title == FOLLOW_UP_TITLE]
        assert follow.depends_on == [edition.id]
        engine._wait_for_dependencies(project)
        assert follow.column == model.BLOCKED and follow.waiting
        # Work merged while it waits still collects in the one ticket.
        engine._follow_up(project, second)
        assert [e["ticket"] for e in follow.checklist] == [first.id,
                                                           second.id]
        assert len([t for t in project.tickets.values()
                    if t.title == FOLLOW_UP_TITLE]) == 1
        # Cancelled, the first edition is this ticket's to write.
        project.move(edition, model.CANCELLED, model.AUTHOR_HUMAN)
        engine._wait_for_dependencies(project)
        assert follow.column == model.BACKLOG and follow.whole_manual
        assert engine.stage_for(follow) == model.STAGE_OUTLINE
        # As it is of one opened after that.
        project.move(follow, model.CANCELLED, model.AUTHOR_HUMAN)
        engine._follow_up(project, second)
        later = list(project.tickets.values())[-1]
        assert later.title == FOLLOW_UP_TITLE and later.whole_manual
        assert later.depends_on == []


def test_a_follow_up_carries_each_merged_tickets_criteria(ws, engine,
                                                          settings):
    """DB-027: the criteria are the docs reviewer's checklist."""
    project = _manual_project(ws, engine, settings)
    first = project.new_ticket("Add due dates")
    first.design = {"summary": "Todos get dates.", "acceptance_criteria": [
        "`todo add --due DATE` sets a due date", "`todo list` shows it"]}
    second = project.new_ticket("Faster start")
    second.design = {"summary": "Loads lazily.",
                     "acceptance_criteria": "- Starts in under 100 ms"}
    third = project.new_ticket("Refactor", "No criteria here.")
    with ws.lock:
        for merged in (first, second, third):
            engine._follow_up(project, merged)
    [follow] = [t for t in project.tickets.values()
                if t.title == "Manual: bring it up to date with merged work"]
    assert follow.checklist == [
        {"ticket": first.id, "title": "Add due dates", "criteria": [
            "`todo add --due DATE` sets a due date", "`todo list` shows it"]},
        {"ticket": second.id, "title": "Faster start",
         "criteria": ["Starts in under 100 ms"]},
        {"ticket": third.id, "title": "Refactor", "criteria": []}]
    text = follow.description
    at = text.index(f"## {first.id}: Add due dates")
    assert text.index("1. `todo add --due DATE` sets a due date", at) < \
        text.index(f"## {second.id}: Faster start")
    assert "1. Starts in under 100 ms" in text
    assert text.count("Its acceptance criteria") == 2
    again = Workspace(ws.root).load().projects[project.slug]
    assert again.tickets[follow.id].checklist == follow.checklist


def test_motifs_are_suggested_and_kept(ws, engine, script, settings):
    project = _manual_project(ws, engine, settings)
    script.add("motif", json.dumps({"motifs": [
        {"name": "Signal box", "description": "A railway signal box at "
         "dusk: levers, brass plates.", "field": "#223344"}]}))
    assert engine.suggest_motifs(project, "something about railways")
    assert not engine.suggest_motifs(project)
    settle(engine)
    [motif] = engine.suggested_motifs(project)
    assert motif.name == "Signal box" and motif.source == "suggested"
    prompt = script.calls()[-1]["prompt"]
    assert "something about railways" in prompt
    assert "Chart room" in prompt                    # the current motif
    engine.set_motif(project, motif)
    from yardarm import manual
    assert manual.load_motif(project.manual_dir).name == "Signal box"


COVER_SVG = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 300 400">'
             '<rect width="300" height="400" fill="#12332e"/>'
             '<circle cx="150" cy="200" r="90" fill="none" stroke="#b8913a"/>'
             '</svg>')


def test_the_cover_is_drawn_in_the_motif_and_must_pass_its_check(
        ws, engine, script, settings):
    from yardarm import manual
    from yardarm.cover_template import COVER_LATEX
    from test_manual import good_files
    project = _manual_project(ws, engine, settings)
    writing, cover = sorted(project.tickets.values(), key=lambda t: t.id)
    with ws.lock:
        project.move(writing, model.BLOCKED, model.AUTHOR_HUMAN)
    # Choosing another motif before it is drawn redirects the same ticket.
    engine.set_motif(project, manual.MOTIF_BY_KEY["ledger"])
    assert cover.title.endswith("in the Ledger motif")
    assert len(project.tickets) == 2
    files = dict(good_files())
    files["manual/motif.json"] = json.dumps(
        manual.MOTIF_BY_KEY["ledger"].to_dict())
    # A manual that passes, but no cover yet: back it comes.
    script.add("implement",
               {"final": "YARDARM-RESULT: DONE", "write": files},
               {"final": "YARDARM-RESULT: DONE",
                "write": {"manual/cover.latex": COVER_LATEX,
                          "manual/cover.svg": COVER_SVG}})
    started(engine, project)
    drive(engine, lambda: cover.attempts == 1)
    assert "cover.latex is missing" in cover.comments[-1]["text"]
    drive(engine, lambda: cover.column == model.REVIEW)
    prompt = next(c["prompt"] for c in script.calls()
                  if c["stage"] == "implement")
    assert "Ledger" in prompt and "@@cover-width@@" in prompt
    review = [c["prompt"] for c in script.calls() if c["stage"] == "test"]
    assert "motif's world" in review[-1]


@needs_git
def test_done_re_tests_on_the_latest_workspace_before_merging(
        ws, engine, script, settings):
    script.add("implement",
               {"final": "YARDARM-RESULT: DONE", "write": {"a.txt": "a\n"}},
               {"final": "YARDARM-RESULT: DONE", "write": {"b.txt": "b\n"}})
    project = git_project(ws, settings)
    first = project.new_ticket("First")
    second = project.new_ticket("Second")
    started(engine, project)
    drive(engine, lambda: first.column == model.REVIEW
          and second.column == model.REVIEW)
    engine.pause_project(project, stop_running=True)
    engine.move_ticket(project, first, model.DONE)
    assert first.column == model.DONE          # tested on main as it is
    engine.move_ticket(project, second, model.DONE)
    # main moved on: not merged yet, but brought up to date and re-tested.
    assert second.column == model.TESTING and second.land_on_pass
    assert "tested again on top of it" in second.comments[-1]["text"]
    assert "Start the project" in second.comments[-1]["text"]
    assert not os.path.exists(os.path.join(project.workspace_dir, "b.txt"))
    assert os.path.exists(os.path.join(project.worktree_dir(second.id),
                                       "a.txt"))
    tests_before = sum(1 for c in script.calls() if c["stage"] == "test")
    engine.start_project(project)
    drive(engine, lambda: second.column == model.DONE)
    assert sum(1 for c in script.calls() if c["stage"] == "test") \
        == tests_before + 1
    assert not second.land_on_pass
    assert os.path.exists(os.path.join(project.workspace_dir, "b.txt"))
    assert not os.path.exists(project.worktree_dir(second.id))
    assert second.history[-1]["actor"] == model.AUTHOR_SYSTEM


@needs_git
def test_a_failed_re_test_merges_nothing(ws, engine, script, settings):
    script.add("implement",
               {"final": "YARDARM-RESULT: DONE", "write": {"a.txt": "a\n"}},
               {"final": "YARDARM-RESULT: DONE", "write": {"b.txt": "b\n"}})
    project = git_project(ws, settings)
    first = project.new_ticket("First")
    second = project.new_ticket("Second")
    started(engine, project)
    drive(engine, lambda: first.column == model.REVIEW
          and second.column == model.REVIEW)
    engine.pause_project(project, stop_running=True)
    engine.move_ticket(project, first, model.DONE)
    engine.move_ticket(project, second, model.DONE)
    # The stub picks its answer by its own count of a stage's calls --
    # read from its counts file, since two runs at once can make that
    # differ from the number of calls logged.
    with open(script.path + ".counts", encoding="utf-8") as handle:
        done = json.load(handle).get("test", 0)
    script.add("test", *(["YARDARM-RESULT: PASS"] * done),
               {"final": "YARDARM-RESULT: FAIL: breaks with First"})
    engine.start_project(project)
    drive(engine, lambda: second.column == model.IN_PROCESS)
    assert not second.land_on_pass
    assert "Nothing was merged" in second.comments[-1]["text"]
    assert not os.path.exists(os.path.join(project.workspace_dir, "b.txt"))


# ---------------------------------------------------------------------------
# Auto-approve: the tester's PASS is the approval
# ---------------------------------------------------------------------------

def test_auto_approve_puts_a_passing_ticket_in_done(ws, engine, script):
    project = make(ws)
    engine.set_auto_approve(project, True)
    ticket = project.new_ticket("Add due dates")
    started(engine, project)
    drive(engine, lambda: ticket.column == model.DONE)
    moves = [(h["to"], h["actor"]) for h in ticket.history]
    # It still went through Review: only the waiting there is skipped.
    assert moves[-2:] == [(model.REVIEW, model.AUTHOR_SYSTEM),
                          (model.DONE, model.AUTHOR_SYSTEM)]
    assert "auto-approved" in ticket.history[-1]["why"]
    assert any("Auto-approve on" in line.text
               for line in project.log_snapshot())


def test_without_auto_approve_a_passed_ticket_waits(ws, engine, script):
    project = make(ws)
    ticket = project.new_ticket("Add due dates")
    started(engine, project)
    drive(engine, lambda: ticket.column == model.REVIEW)
    engine.tick()
    settle(engine)
    assert ticket.column == model.REVIEW


def test_auto_approve_waits_for_the_project_to_run(ws, engine, script):
    project = make(ws)
    ticket = project.new_ticket("Add due dates")
    with ws.lock:
        project.move(ticket, model.REVIEW, model.AUTHOR_SYSTEM)
    engine.set_auto_approve(project, True)
    engine.tick()
    assert ticket.column == model.REVIEW            # paused: nothing moves
    started(engine, project)
    engine.tick()
    assert ticket.column == model.DONE              # what was waiting goes
    engine.set_auto_approve(project, False)
    assert not project.auto_approve


def test_auto_approve_blocks_a_ticket_that_will_not_merge(ws, engine,
                                                          settings,
                                                          monkeypatch):
    project = make(ws)
    ticket = project.new_ticket("Add due dates")
    monkeypatch.setattr(engine, "_land",
                        lambda p, t: (model.IN_PROCESS, "the merge failed"))
    for attempt in range(1, settings.max_attempts + 1):
        with ws.lock:
            project.move(ticket, model.REVIEW, model.AUTHOR_SYSTEM)
            engine._auto_approve(project)
        if attempt < settings.max_attempts:
            assert ticket.column == model.IN_PROCESS
            assert ticket.history[-1]["why"] == \
                "auto-approved: the merge failed"
    assert ticket.column == model.BLOCKED
    assert "would not merge" in ticket.history[-1]["why"]


@needs_git
def test_auto_approve_merges_what_passed(ws, engine, script, settings):
    project = git_project(ws, settings)
    engine.set_auto_approve(project, True)
    ticket = project.new_ticket("Add due dates")
    started(engine, project)
    drive(engine, lambda: ticket.column == model.DONE)
    assert os.path.exists(os.path.join(project.workspace_dir, "built.txt"))
    assert f"{ticket.id}: Add due dates" in _git(
        project.workspace_dir, "log", "--format=%s", "HEAD")
    assert not os.path.exists(project.worktree_dir(ticket.id))


@needs_git
def test_auto_approve_re_tests_on_the_latest_workspace(ws, engine, script,
                                                       settings):
    script.add("implement",
               {"final": "YARDARM-RESULT: DONE", "write": {"a.txt": "a\n"}},
               {"final": "YARDARM-RESULT: DONE", "write": {"b.txt": "b\n"}})
    project = git_project(ws, settings)
    engine.set_auto_approve(project, True)
    first = project.new_ticket("First")
    second = project.new_ticket("Second")
    started(engine, project)
    drive(engine, lambda: first.column == model.DONE
          and second.column == model.DONE)
    for name in ("a.txt", "b.txt"):
        assert os.path.exists(os.path.join(project.workspace_dir, name))


@needs_git
def test_start_up_tidies_what_a_crash_left(ws, settings, script):
    import subprocess
    project = git_project(ws, settings)
    engine = Engine(ws, settings)
    kept = project.new_ticket("Still going")
    gone = project.new_ticket("Finished")
    repo = project.workspace_dir
    from yardarm import branches
    for ticket in (kept, gone):
        assert branches.open_worktree(repo, project.worktree_dir(ticket.id),
                                      ticket.id)[0]
    with ws.lock:
        project.move(gone, model.DONE, model.AUTHOR_HUMAN)
    # Unmerged work on a ticket that is Done stays; a folder git never
    # made a worktree goes; so do stale locks and a half-done merge.
    with open(os.path.join(project.worktree_dir(gone.id), "x.txt"), "w") as f:
        f.write("x\n")
    branches.commit_ticket(project.worktree_dir(gone.id), "unmerged work")
    os.makedirs(os.path.join(project.worktrees_dir, "stray"))
    open(os.path.join(repo, ".git", "index.lock"), "w").close()
    subprocess.run(["git", "branch", "yardarm/OLD-001"], cwd=repo,
                   check=True)
    engine.recover()
    text = "\n".join(line.text for line in project.log_snapshot())
    assert not os.path.exists(os.path.join(repo, ".git", "index.lock"))
    assert not os.path.exists(os.path.join(project.worktrees_dir, "stray"))
    assert not os.path.exists(project.worktree_dir(gone.id))
    assert os.path.exists(project.worktree_dir(kept.id))
    heads = _git(repo, "branch", "--list", "yardarm/*")
    assert "OLD-001" not in heads                 # merged: deleted
    assert gone.id in heads                       # unmerged: kept
    assert f"kept yardarm/{gone.id}" in text
    assert "stale lock" in text


def test_a_ticket_over_its_token_cap_is_held(ws, engine, script, settings):
    settings.ticket_tokens = 25000
    settings.usd_per_million_input = 1.0
    settings.usd_per_million_output = 10.0
    script.add("design", {"final": json.dumps(good_design()),
                          "lines": ["thinking", "tokens used", "20,000"]})
    script.add("implement", {"final": "YARDARM-RESULT: DONE",
                             "lines": ["tokens used: 9,000"]})
    project = make(ws)
    ticket = project.new_ticket("Add due dates")
    started(engine, project)
    drive(engine, lambda: ticket.column == model.BLOCKED)
    assert ticket.usage.tokens == 29000
    assert "over its cap" in ticket.comments[-1]["text"]
    assert [r.get("usage", {}).get("total") for r in ticket.runs] == \
        [20000, 9000]
    assert project.usage().tokens == 29000
    log = "\n".join(line.text for line in project.log_snapshot())
    assert "used 20k tokens" in log
    # A person moving it on gives it a fresh allowance.
    engine.move_ticket(project, ticket, model.TESTING)
    assert ticket.budget_from == 29000
    drive(engine, lambda: ticket.column == model.REVIEW)


def test_planning_tokens_count_for_the_project(ws, engine, script):
    script.add("plan", {"final": json.dumps({"tickets": [
        {"title": "One", "description": "x"}]}),
        "lines": ["tokens used", "1,500"]})
    project = make(ws)
    engine.plan(project)
    settle(engine)
    assert project.usage().tokens == 1500
    assert Project(project.path).load().usage().tokens == 1500


@needs_git
def test_a_branch_from_before_the_rename_is_taken_over(ws, settings, script):
    from yardarm import branches
    project = git_project(ws, settings)
    ticket = project.new_ticket("Old work")
    repo = project.workspace_dir
    branches.open_worktree(repo, project.worktree_dir(ticket.id), ticket.id)
    _git(repo, "branch", "-m", f"yardarm/{ticket.id}",
         f"dropbuild/{ticket.id}")
    Engine(ws, settings).recover()
    heads = _git(repo, "branch", "--list")
    assert f"yardarm/{ticket.id}" in heads and "dropbuild/" not in heads
    assert branches.has_branch(repo, ticket.id)
    assert os.path.exists(project.worktree_dir(ticket.id))


# ---------------------------------------------------------------------------
# Holding one ticket, and cancelling one
# ---------------------------------------------------------------------------

def test_holding_a_ticket_stops_it_and_leaves_the_rest_working(
        ws, engine, script, settings):
    settings.max_parallel = 2
    settings.project_parallel = 2
    script.add("design", {"final": json.dumps(good_design()), "sleep": 30},
               {"final": json.dumps(good_design()), "sleep": 30})
    project = make(ws)
    held = project.new_ticket("Add due dates")
    other = project.new_ticket("Add lists")
    started(engine, project)
    engine.tick()
    assert {t.ticket_id for t in engine.tasks_for(project)} == {held.id,
                                                               other.id}
    assert engine.hold_ticket(project, held, True) is True
    wait_for(lambda: engine.task_for(project, held.id) is None,
             what="the held ticket's run to stop")
    assert held.runs[-1]["outcome"] == "stopped"
    assert held.column == model.BACKLOG and held.held
    # The other ticket's run goes on, and the project is still running.
    going = engine.task_for(project, other.id)
    assert going is not None and not going.discard
    assert project.state == model.RUNNING
    # Nothing starts on the held ticket, however often the engine looks.
    engine.tick()
    assert engine.task_for(project, held.id) is None
    assert held not in engine.candidates(project)
    # The hold is kept in the ticket's file.
    with ws.lock:
        project.load()
    held = project.tickets[held.id]
    assert held.held
    assert any("Held by you; its run was stopped" in line.text
               for line in project.log_snapshot())
    engine.move_ticket(project, project.tickets[other.id], model.BLOCKED)
    settle(engine)
    # Released, it is a candidate again and is picked up.
    assert engine.hold_ticket(project, held, False) is False
    assert not held.held and held in engine.candidates(project)
    # Two stubs started at once can take the same answer, so the second
    # slow one may still be queued: the good answer from here on.
    script.queues.clear()
    script.save()
    drive(engine, lambda: held.design_complete)


def test_a_held_ticket_in_review_is_not_auto_approved(ws, engine, script):
    project = make(ws)
    ticket = project.new_ticket("Add due dates")
    started(engine, project)
    drive(engine, lambda: ticket.column == model.REVIEW)
    engine.hold_ticket(project, ticket, True)
    engine.set_auto_approve(project, True)
    engine.tick()
    settle(engine)
    assert ticket.column == model.REVIEW
    engine.hold_ticket(project, ticket, False)
    engine.tick()
    settle(engine)
    assert ticket.column == model.DONE


def test_a_move_by_a_person_clears_a_hold(ws, engine, script):
    project = make(ws)
    ticket = project.new_ticket("Add due dates")
    engine.hold_ticket(project, ticket, True)
    engine.move_ticket(project, ticket, model.IN_PROCESS)
    assert not ticket.held


def test_cancelling_a_ticket_stops_its_run_and_it_is_never_worked_on(
        ws, engine, script):
    script.add("design", {"final": json.dumps(good_design()), "sleep": 30})
    project = make(ws)
    ticket = project.new_ticket("Add due dates")
    started(engine, project)
    engine.tick()
    wait_for(lambda: os.path.exists(script.path + ".calls"),
             what="the run to start")
    engine.move_ticket(project, ticket, model.CANCELLED)
    settle(engine)
    assert ticket.column == model.CANCELLED
    assert ticket.runs[-1]["outcome"] == "stopped"
    assert ticket.history[-1]["to"] == model.CANCELLED
    engine.tick()
    assert engine.tasks == {} and engine.candidates(project) == []
    # It is kept, and read back as cancelled.
    with ws.lock:
        project.load()
    ticket = project.tickets[ticket.id]
    assert ticket.column == model.CANCELLED
    assert project.counts()[model.CANCELLED] == 1
    # Moved back, it is worked on again.
    engine.move_ticket(project, ticket, model.BACKLOG)
    script.add("design", {"final": json.dumps(good_design())})
    drive(engine, lambda: ticket.design_complete)


@needs_git
def test_a_cancelled_ticket_merges_nothing_and_keeps_its_branch(
        ws, engine, script, settings):
    project = git_project(ws, settings)
    ticket = project.new_ticket("Add due dates")
    engine.set_auto_approve(project, False)
    started(engine, project)
    drive(engine, lambda: ticket.column == model.REVIEW)
    engine.pause_project(project, stop_running=True)
    engine.move_ticket(project, ticket, model.CANCELLED)
    engine.set_auto_approve(project, True)
    engine.restart_project(project)        # tidies, and runs again
    engine.tick()
    settle(engine)
    assert ticket.column == model.CANCELLED
    assert not os.path.exists(os.path.join(project.workspace_dir,
                                           "built.txt"))
    assert os.path.isdir(project.worktree_dir(ticket.id))
    assert _git(project.workspace_dir, "branch", "--list",
                f"yardarm/{ticket.id}").strip()
    # Brought back to Review and marked done, its work lands after all.
    engine.pause_project(project, stop_running=True)
    engine.move_ticket(project, ticket, model.REVIEW)
    engine.move_ticket(project, ticket, model.DONE)
    assert ticket.column == model.DONE
    assert os.path.exists(os.path.join(project.workspace_dir, "built.txt"))


def test_a_ticket_file_keeps_held_and_cancelled():
    ticket = model.Ticket(id="TA-001", title="Thing")
    ticket.column = model.CANCELLED
    ticket.held = True
    back = model.Ticket.from_dict(json.loads(json.dumps(ticket.to_dict())))
    assert back.column == model.CANCELLED and back.held
    old = model.Ticket.from_dict({"id": "TA-002", "title": "Old"})
    assert old.column == model.BACKLOG and not old.held
    assert model.lane(model.CANCELLED) == model.DONE
    assert model.column_title(model.CANCELLED) == "Cancelled"


# ---------------------------------------------------------------------------
# Tickets that wait for others
# ---------------------------------------------------------------------------

def test_planning_records_what_each_ticket_waits_for(ws, engine, script):
    project = make(ws)
    old = project.new_ticket("Write the first feature")
    script.add("plan", json.dumps({"tickets": [
        {"title": "Lay the foundations", "priority": "high"},
        {"title": "Build on them", "depends_on": [1, old.id]},
        {"title": "Then this", "depends_on": [2, 3, 9, "ZZ-001"]},
        {"title": "Write the first feature"},           # already there
        {"title": "Free standing", "depends_on": []},
    ]}))
    engine.plan(project)
    settle(engine)
    by_title = {t.title: t for t in project.tickets.values()}
    base = by_title["Lay the foundations"]
    on_top = by_title["Build on them"]
    # Only earlier tickets, or ones already there; not itself, not later
    # ones, not tickets that do not exist.
    assert base.depends_on == []
    assert on_top.depends_on == [base.id, old.id]
    assert by_title["Then this"].depends_on == [on_top.id]
    assert by_title["Free standing"].depends_on == []
    assert any("4 tickets to the Backlog, 2 of them waiting for others"
               in line.text for line in project.log_snapshot())
    with ws.lock:
        project.load()
    assert project.tickets[on_top.id].depends_on == [base.id, old.id]


def test_a_ticket_waits_in_blocked_and_comes_back_by_itself(
        ws, engine, script):
    project = make(ws)
    first = project.new_ticket("Lay the foundations")
    second = project.new_ticket("Build on them")
    second.depends_on = [first.id]
    project.save_ticket(second)
    # Paused, nothing moves, but it is not a candidate either.
    engine.tick()
    assert second.column == model.BACKLOG
    assert engine.candidates(project) == [first]
    started(engine, project)
    drive(engine, lambda: first.column == model.REVIEW)
    assert second.column == model.BLOCKED and second.waiting
    assert second.wait_from == model.BACKLOG
    assert second.runs == []
    assert "waiting for" in second.history[-1]["why"]
    # The first is marked done: the second comes back and is worked on.
    engine.pause_project(project, stop_running=True)
    engine.move_ticket(project, first, model.DONE)
    engine.start_project(project)
    drive(engine, lambda: second.column == model.REVIEW)
    moves = [(h["from"], h["to"]) for h in second.history]
    assert (model.BLOCKED, model.BACKLOG) in moves
    assert not second.waiting
    assert any("what it waited for is finished" in h.get("why", "")
               for h in second.history)


def test_a_cancelled_dependency_holds_nothing_up(ws, engine, script):
    project = make(ws)
    first = project.new_ticket("Lay the foundations")
    second = project.new_ticket("Build on them")
    second.depends_on = [first.id]
    project.save_ticket(second)
    engine.hold_ticket(project, first, True)
    started(engine, project)
    engine.tick()
    settle(engine)
    assert second.column == model.BLOCKED and second.waiting
    engine.move_ticket(project, first, model.CANCELLED)
    engine.tick()
    assert second.column == model.BACKLOG and not second.waiting
    settle(engine)


def test_a_person_moving_a_waiting_ticket_starts_it_afresh(
        ws, engine, script):
    project = make(ws)
    first = project.new_ticket("Lay the foundations")
    second = project.new_ticket("Build on them")
    second.depends_on = [first.id]
    engine.hold_ticket(project, first, True)
    started(engine, project)
    engine.tick()
    settle(engine)
    assert second.waiting
    engine.move_ticket(project, second, model.IN_PROCESS)
    assert not second.waiting and not second.wait_from
    # It still cannot start: the next look sends it back to wait.
    engine.tick()
    assert second.column == model.BLOCKED and second.waiting
    assert second.wait_from == model.IN_PROCESS
    settle(engine)


def test_set_dependencies_keeps_only_what_can_be_waited_for(
        ws, engine, script):
    project = make(ws)
    a = project.new_ticket("A")
    b = project.new_ticket("B")
    c = project.new_ticket("C")
    assert engine.set_dependencies(project, b, [a.id.lower(), a.id]) == []
    assert b.depends_on == [a.id]
    assert engine.set_dependencies(project, c, [b.id]) == []
    notes = engine.set_dependencies(project, a, [c.id, a.id, "ZZ-009", ""])
    # A waiting on C, which waits on B, which waits on A: never.
    assert notes == [f"{c.id} already waits for {a.id}",
                     f"{a.id} is this ticket",
                     f"ZZ-009 is not a ticket of {project.name}"]
    assert a.depends_on == []
    assert engine.set_dependencies(project, b, []) == []
    assert b.depends_on == []
    assert any(f"Depends on {a.id}" in line.text
               for line in project.log_snapshot())


# ---------------------------------------------------------------------------
# Testers side by side (fan_out, DB-019)
# ---------------------------------------------------------------------------

def test_criteria_are_shared_out_evenly_and_in_order():
    assert share_out(5, 3) == [[1, 2], [3, 4], [5]]
    assert share_out(5, 2) == [[1, 2, 3], [4, 5]]
    assert share_out(4, 4) == [[1], [2], [3], [4]]
    assert share_out(7, 3) == [[1, 2, 3], [4, 5], [6, 7]]


def _tester(part: int, parts: int = 3) -> str:
    return f"You are tester {part} of {parts},"


def _test_runs(ticket) -> list:
    return [run for run in ticket.runs if run["stage"] == "test"]


def test_testers_run_side_by_side_and_all_must_pass(ws, engine, script,
                                                     settings):
    settings.max_parallel = 4
    settings.fan_out = 3
    for part in (1, 2, 3):
        script.match("test", _tester(part),
                     {"final": f"Tester {part}: my criteria hold.\n"
                               "YARDARM-RESULT: PASS", "sleep": 1})
    project = make(ws)
    ticket = project.new_ticket("Add due dates")
    started(engine, project)
    drive(engine, lambda: ticket.column == model.REVIEW)

    tests = _test_runs(ticket)
    assert [(r["part"], r["parts"]) for r in tests] == [(1, 3), (2, 3), (3, 3)]
    # Five criteria, shared out as evenly as they go, neighbours together.
    assert [r["criteria"] for r in tests] == [[1, 2], [3, 4], [5]]
    assert [r["outcome"] for r in tests] == ["passed"] * 3
    assert len({r["log"] for r in tests}) == 3
    calls = [c for c in script.calls() if c["stage"] == "test"]
    assert len(calls) == 3
    # Each slept a second, and all three had started before any could end.
    times = sorted(c["time"] for c in calls)
    assert times[-1] - times[0] < 0.9
    by_part = {part: next(c["prompt"] for c in calls
                          if _tester(part) in c["prompt"])
               for part in (1, 2, 3)}
    assert "criteria 1-2" not in by_part[1]      # the prompt lists them
    assert "\n3. Acceptance criteria item 3" in by_part[2]
    assert "\n1. Acceptance criteria item 1" not in by_part[2]
    assert "whole test suite" in by_part[1]
    assert "tester 1 runs the project's whole suite" in by_part[2]
    assert "_part3" in by_part[3]
    # One comment carries every tester's summary.
    summary = next(c["text"] for c in reversed(ticket.comments)
                   if c.get("stage") == "test")
    assert "Tester 1 of 3 (criteria 1-2):" in summary
    assert "Tester 3 of 3 (criterion 5):" in summary
    log = "\n".join(line.text for line in project.log_snapshot())
    assert "runs 3-5, 3 testers side by side" in log
    assert "[2/3] " in log


def test_one_failing_tester_fails_the_ticket(ws, engine, script, settings):
    settings.max_parallel = 3
    settings.fan_out = 3
    script.match("test", _tester(2),
                 {"final": "Criterion 3 does not hold.\n"
                           "YARDARM-RESULT: FAIL: the due date is lost on "
                           "save"})
    project = make(ws)
    ticket = project.new_ticket("Add due dates")
    started(engine, project)
    drive(engine, lambda: any(r["outcome"] == "failed tests"
                              for r in ticket.runs))
    assert ticket.column == model.IN_PROCESS
    assert ticket.attempts == 1
    assert [r["outcome"] for r in _test_runs(ticket)] == \
        ["passed", "failed tests", "passed"]
    failed = next(c["text"] for c in reversed(ticket.comments)
                  if c["text"].startswith("Tests failed"))
    assert failed.startswith("Tests failed: Tester 2 of 3 (criteria 3-4): "
                             "the due date is lost on save")


def test_a_tester_with_no_verdict_fails_the_run(ws, engine, script,
                                                 settings):
    settings.max_parallel = 3
    settings.fan_out = 3
    script.match("test", _tester(3), {"final": "I looked around."})
    project = make(ws)
    ticket = project.new_ticket("Add due dates")
    started(engine, project)
    drive(engine, lambda: any(r["outcome"] == "failed"
                              for r in ticket.runs))
    # A broken tester is a failed run, tried again, never a pass.
    assert ticket.column == model.TESTING
    assert ticket.attempts == 1
    assert ticket.retry_after > time.time()
    assert [r["outcome"] for r in _test_runs(ticket)] == \
        ["passed", "passed", "failed"]
    assert any(c["text"].startswith("Runs 3-5 (test) failed: Tester 3 of 3 "
                                    "(criterion 5) (run 5): the tester gave "
                                    "no PASS or FAIL")
               for c in ticket.comments)


def test_a_tester_whose_verdict_came_before_its_last_word_passes(
        ws, engine, script, settings):
    # DB-043: every test the tester ran passed, and it said PASS, but its
    # final message was what it said after that.
    settings.max_parallel = 3
    settings.fan_out = 3
    script.match("test", _tester(2),
                 {"lines": ["Criteria 3 and 4 hold: ran todo due and saw "
                            "the date.", "YARDARM-RESULT: PASS",
                            "Removing my temporary folder."],
                  "final": "Removed my temporary folder."})
    project = make(ws)
    ticket = project.new_ticket("Add due dates")
    started(engine, project)
    drive(engine, lambda: ticket.column == model.REVIEW)
    assert [r["outcome"] for r in _test_runs(ticket)] == ["passed"] * 3
    assert ticket.attempts == 0
    log = "\n".join(line.text for line in project.log_snapshot())
    assert ("Tester 2 of 3 (criteria 3-4): no YARDARM-RESULT: line in the "
            "final message; took PASS from earlier in what it said") in log


def test_a_tester_with_no_verdict_says_how_it_ended(ws, engine, script,
                                                    settings):
    script.add("test", {"final": "I ran the tests."})
    project = make(ws)
    ticket = project.new_ticket("Add due dates")
    started(engine, project)
    drive(engine, lambda: any(r["outcome"] == "failed" for r in ticket.runs))
    assert any("the tester gave no PASS or FAIL; its final message ended: "
               "\u201cI ran the tests.\u201d" in c["text"]
               for c in ticket.comments)


def test_a_build_whose_done_came_before_its_last_word_is_done(
        ws, engine, script):
    script.add("implement", {"lines": ["Built it.", "YARDARM-RESULT: DONE"],
                             "final": "One more look: all good."})
    project = make(ws)
    ticket = project.new_ticket("Add due dates")
    started(engine, project)
    drive(engine, lambda: ticket.column == model.REVIEW)
    log = "\n".join(line.text for line in project.log_snapshot())
    assert "took DONE from earlier in what it said" in log


EROFS = ("bash: cannot create temp file for here-document: Read-only file "
         "system")


def test_a_design_going_round_on_a_read_only_disk_is_stopped(ws, engine,
                                                             script):
    # DB-044: stopped by yardarm, it is a failed attempt with the reason,
    # never a run a person stopped (which would start again at once).
    script.add("design", {"lines": [EROFS] * 12, "final": "Trying again."})
    project = make(ws)
    ticket = project.new_ticket("Add due dates")
    started(engine, project)
    drive(engine, lambda: ticket.design_attempts == 1)
    assert ticket.runs[0]["outcome"] == "failed"
    log = "\n".join(line.text for line in project.log_snapshot())
    assert "stopped: it kept trying to write where it may not" in log


def test_a_tester_going_round_on_a_read_only_disk_fails_the_run(
        ws, engine, script):
    script.add("test", {"lines": [EROFS] * 12, "final": "Trying again."})
    project = make(ws)
    ticket = project.new_ticket("Add due dates")
    started(engine, project)
    drive(engine, lambda: any(r["outcome"] == "failed" for r in ticket.runs))
    assert ticket.attempts == 1
    assert any("(test) failed: stopped: it kept trying to write where it "
               "may not" in c["text"] for c in ticket.comments)


def test_fan_out_stays_inside_max_parallel(ws, engine, script, settings):
    settings.max_parallel = 2
    settings.fan_out = 3
    project = make(ws)
    ticket = project.new_ticket("Add due dates")
    started(engine, project)
    drive(engine, lambda: ticket.column == model.REVIEW)
    assert [r["criteria"] for r in _test_runs(ticket)] == [[1, 2, 3], [4, 5]]


def test_testers_take_room_from_other_tickets(ws, engine, script, settings):
    settings.max_parallel = 3
    settings.project_parallel = 2
    settings.fan_out = 2
    project = make(ws)
    first = project.new_ticket("First")
    second = project.new_ticket("Second")
    with engine.lock:
        for ticket in (first, second):
            ticket.design = good_design()
            ticket.design_status = model.DESIGN_COMPLETE
            project.move(ticket, model.TESTING, model.AUTHOR_HUMAN)
    script.add("test", *[{"final": "YARDARM-RESULT: PASS", "sleep": 1}
                         for _ in range(4)])
    started(engine, project)
    engine.tick()
    # Two testers for the first ticket leave room for one run, not two.
    assert engine.task_for(project, first.id).size == 2
    assert engine.task_for(project, second.id).size == 1
    assert engine.status() == "Agents 3/3"
    settle(engine)


def test_a_project_sets_its_own_testers(ws, engine, script, settings):
    settings.max_parallel = 4
    project = make(ws)
    project.fan_out = 2
    ticket = project.new_ticket("Add due dates")
    started(engine, project)
    drive(engine, lambda: ticket.column == model.REVIEW)
    assert [r["parts"] for r in _test_runs(ticket)] == [2, 2]


def test_only_a_code_tickets_test_fans_out(ws, engine, script, settings):
    settings.max_parallel = 4
    settings.fan_out = 3
    project = make(ws)
    ticket = project.new_ticket("Add due dates")
    started(engine, project)
    drive(engine, lambda: ticket.column == model.REVIEW)
    assert [r.get("parts") for r in ticket.runs
            if r["stage"] != "test"] == [None, None]


def test_stopping_stops_every_tester(ws, engine, script, settings):
    settings.max_parallel = 3
    settings.fan_out = 3
    script.add("test", *[{"final": "YARDARM-RESULT: PASS", "sleep": 30}
                         for _ in range(3)])
    project = make(ws)
    ticket = project.new_ticket("Add due dates")
    started(engine, project)
    drive(engine, lambda: ticket.column == model.TESTING)
    engine.tick()
    wait_for(lambda: len([c for c in script.calls()
                          if c["stage"] == "test"]) == 3,
             what="three testers to start")
    began = time.monotonic()
    engine.pause_project(project, stop_running=True)
    settle(engine)
    assert time.monotonic() - began < 15
    assert [r["outcome"] for r in _test_runs(ticket)] == ["stopped"] * 3
    assert ticket.column == model.TESTING
    assert ticket.active is None


def test_the_token_cap_counts_every_tester(ws, engine, script, settings):
    settings.ticket_tokens = 25000
    settings.max_parallel = 3
    settings.fan_out = 3
    script.add("design", {"final": json.dumps(good_design()),
                          "lines": ["tokens used: 20,000"]})
    script.add("implement", {"final": "YARDARM-RESULT: DONE",
                             "lines": ["tokens used: 1,000"]})
    script.match("test", _tester(1), {"final": "YARDARM-RESULT: PASS",
                                      "lines": ["tokens used: 9,000"]})
    for part in (2, 3):
        script.match("test", _tester(part),
                     {"final": "YARDARM-RESULT: PASS", "sleep": 30})
    project = make(ws)
    ticket = project.new_ticket("Add due dates")
    started(engine, project)
    began = time.monotonic()
    drive(engine, lambda: ticket.column == model.BLOCKED)
    # The first tester took the ticket past its cap, so the others were
    # stopped rather than left to spend more.
    assert time.monotonic() - began < 25
    assert [r["outcome"] for r in _test_runs(ticket)] == \
        ["passed", "stopped", "stopped"]
    assert ticket.usage.tokens == 30000
    assert "over its cap" in ticket.comments[-1]["text"]


# ---------------------------------------------------------------------------
# The project's own checks (DB-020)
# ---------------------------------------------------------------------------

def _check_comment(ticket) -> str:
    return next(c["text"] for c in reversed(ticket.comments)
                if c["text"].startswith("Checks failed"))


def test_failing_checks_send_a_passed_ticket_back(ws, engine, script):
    project = make(ws)
    project.set_check_override("echo checking; echo 'E501 line too long' "
                               ">&2; exit 3")
    ticket = project.new_ticket("Add due dates")
    started(engine, project)
    drive(engine, lambda: ticket.checks)
    assert ticket.column == model.IN_PROCESS
    assert ticket.attempts == 1
    text = _check_comment(ticket)
    assert "the tester passed it, but the project's checks did not" in text
    assert "`echo checking; echo 'E501 line too long' >&2; exit 3` exited 3" \
        in text
    assert "    E501 line too long" in text            # the output's tail
    assert "All acceptance criteria verified." in text  # the tester's word
    assert ticket.comments[-1]["author"] == model.AUTHOR_SYSTEM
    check = ticket.checks[0]
    assert check["exit"] == 3 and check["outcome"] == "failed"
    assert check["after"] == "testing" and check["runs"] == "run 3"
    assert check["seconds"] < 10
    assert os.path.exists(os.path.join(project.path, check["log"]))
    # The tester's own run passed; the checks are what failed.
    assert ticket.runs[-1]["outcome"] == "passed"
    # The builder is told what will be run next time.
    script.add("implement", {"final": "YARDARM-RESULT: DONE"})
    drive(engine, lambda: len(ticket.checks) == 2)
    build = [c for c in script.calls() if c["stage"] == "implement"][-1]
    assert "yardarm itself runs the project's checks" in build["prompt"]
    assert "exit 3" in build["prompt"]


def test_passing_checks_let_the_ticket_reach_review(ws, engine, script):
    project = make(ws)
    project.set_check_override("test -f built.txt")
    ticket = project.new_ticket("Add due dates")
    started(engine, project)
    drive(engine, lambda: ticket.column == model.REVIEW)
    assert len(ticket.checks) == 1
    assert ticket.checks[0]["exit"] == 0
    assert ticket.checks[0]["outcome"] == "passed"
    log = "\n".join(line.text for line in project.log_snapshot())
    assert "running the project's checks: test -f built.txt" in log
    assert "The project's checks passed (test -f built.txt" in log


def test_no_check_command_runs_no_checks(ws, engine, script):
    project = make(ws)
    ticket = project.new_ticket("Add due dates")
    started(engine, project)
    drive(engine, lambda: ticket.column == model.REVIEW)
    assert ticket.checks == []
    assert project.checks == ""
    test = [c for c in script.calls() if c["stage"] == "test"][-1]
    assert "YARDARM-CHECK: <one shell command" in test["prompt"]


def test_the_first_check_command_an_agent_gives_is_kept(ws, engine, script):
    script.add("implement",
               {"final": "Built.\nYARDARM-CHECK: `test -f built.txt`\n"
                         "YARDARM-RESULT: DONE", "write": {"built.txt": "b"}},
               {"final": "YARDARM-CHECK: false\nYARDARM-RESULT: DONE"})
    script.add("test",
               {"final": "YARDARM-CHECK: exit 9\nYARDARM-RESULT: PASS"})
    project = make(ws)
    first = project.new_ticket("First")
    second = project.new_ticket("Second")
    started(engine, project)
    drive(engine, lambda: first.column == model.REVIEW
          and second.column == model.REVIEW)
    assert project.check_command == "test -f built.txt"
    assert project.check_from == first.id
    assert [c["command"] for c in first.checks + second.checks] == \
        ["test -f built.txt"] * 2
    # The line is taken out of the comment, as YARDARM-RUN: is.
    assert not any("YARDARM-CHECK" in c["text"] for c in first.comments)
    with ws.lock:
        reread = Project(project.path).load()
    assert reread.check_command == "test -f built.txt"


def test_the_owners_check_command_is_not_replaced(ws, engine, script):
    script.add("implement",
               {"final": "YARDARM-CHECK: false\nYARDARM-RESULT: DONE"})
    project = make(ws)
    project.set_check_override("true")
    ticket = project.new_ticket("Add due dates")
    started(engine, project)
    drive(engine, lambda: ticket.column == model.REVIEW)
    assert project.check_command == "" and project.checks == "true"
    assert ticket.checks[0]["command"] == "true"
    project.set_check_override("")
    assert project.checks == ""


def test_a_hanging_check_is_stopped_and_fails(ws, engine, script, settings):
    settings.check_minutes = 0.02                     # 1.2 seconds
    project = make(ws)
    project.set_check_override("sleep 30")
    ticket = project.new_ticket("Add due dates")
    started(engine, project)
    began = time.monotonic()
    drive(engine, lambda: ticket.checks)
    assert time.monotonic() - began < 20
    assert ticket.column == model.IN_PROCESS
    assert "`sleep 30` took too long and was stopped after" in \
        _check_comment(ticket)
    assert ticket.checks[0]["outcome"] == "failed"


def test_stopping_a_ticket_stops_its_checks(ws, engine, script):
    project = make(ws)
    project.set_check_override("sleep 30")
    ticket = project.new_ticket("Add due dates")
    started(engine, project)
    drive(engine, lambda: ticket.column == model.TESTING)
    engine.tick()
    wait_for(lambda: any(t.checker is not None
                         for t in list(engine.tasks.values())),
             what="the checks to start")
    task = engine.task_for(project, ticket.id)
    assert "the project's checks are running" in task.what()
    began = time.monotonic()
    engine.pause_project(project, stop_running=True)
    settle(engine)
    assert time.monotonic() - began < 15
    assert ticket.column == model.TESTING
    assert ticket.checks == []
    assert ticket.runs[-1]["outcome"] == "stopped"


def test_side_by_side_testers_share_one_check(ws, engine, script, settings):
    settings.max_parallel = 3
    settings.fan_out = 3
    project = make(ws)
    project.set_check_override("exit 1")
    ticket = project.new_ticket("Add due dates")
    started(engine, project)
    drive(engine, lambda: ticket.checks)
    assert len(ticket.checks) == 1
    assert ticket.checks[0]["runs"] == "runs 3-5"
    assert ticket.column == model.IN_PROCESS
    assert "Tester 2 of 3 (criteria 3-4):" in _check_comment(ticket)


def test_a_failing_tester_runs_no_checks(ws, engine, script):
    script.add("test", {"final": "YARDARM-RESULT: FAIL: broken"})
    project = make(ws)
    project.set_check_override("true")
    ticket = project.new_ticket("Add due dates")
    started(engine, project)
    drive(engine, lambda: ticket.attempts == 1)
    assert ticket.checks == []


def test_a_build_with_no_result_line_is_tried_again(ws, engine, script):
    script.add("implement", {"final": "I made some changes."})
    project = make(ws)
    ticket = project.new_ticket("Add due dates")
    started(engine, project)
    drive(engine, lambda: ticket.attempts == 1)
    assert ticket.column == model.IN_PROCESS
    assert ticket.runs[-1]["outcome"] == "failed"
    assert "had no YARDARM-RESULT: line" in ticket.comments[-1]["text"]
    drive(engine, lambda: ticket.column == model.REVIEW)


@needs_git
def test_the_re_test_before_merging_runs_the_checks(ws, engine, script,
                                                    settings):
    script.add("implement",
               {"final": "YARDARM-RESULT: DONE", "write": {"a.txt": "a\n"}},
               {"final": "YARDARM-RESULT: DONE", "write": {"b.txt": "b\n"}})
    project = git_project(ws, settings)
    # Fails only once both tickets' work is in one tree.
    project.set_check_override("! { test -f a.txt && test -f b.txt; }")
    first = project.new_ticket("First")
    second = project.new_ticket("Second")
    started(engine, project)
    drive(engine, lambda: first.column == model.REVIEW
          and second.column == model.REVIEW)
    engine.pause_project(project, stop_running=True)
    engine.move_ticket(project, first, model.DONE)
    engine.move_ticket(project, second, model.DONE)
    assert second.column == model.TESTING and second.land_on_pass
    engine.start_project(project)
    drive(engine, lambda: second.column == model.IN_PROCESS)
    assert not second.land_on_pass
    assert second.checks[-1]["after"] == "the re-test before merging"
    assert second.checks[-1]["outcome"] == "failed"
    assert "Nothing was merged" in _check_comment(second)
    assert not os.path.exists(os.path.join(project.workspace_dir, "b.txt"))


# ---------------------------------------------------------------------------
# An agent for each stage, and the tester held to the tests (DB-021)
# ---------------------------------------------------------------------------

def _judge(settings) -> None:
    settings.profiles["judge"] = stub_profile("judge")


def _agents(ticket) -> dict:
    return {run["stage"]: run["agent"] for run in ticket.runs}


def test_a_stage_can_have_an_agent_of_its_own(ws, engine, script, settings):
    _judge(settings)
    project = make(ws)
    project.stage_agents["test"] = "judge"
    ticket = project.new_ticket("Add due dates")
    started(engine, project)
    drive(engine, lambda: ticket.column == model.REVIEW)
    assert _agents(ticket) == {"design": "stub", "implement": "stub",
                               "test": "judge"}
    whys = [event.get("why") for event in ticket.history]
    assert "implemented by stub" in whys
    assert "passed testing by judge" in whys
    log = "\n".join(line.text for line in project.log_snapshot())
    assert "Testing started with judge" in log


def test_the_settings_give_every_project_a_stage_agent(ws, engine, script,
                                                       settings):
    _judge(settings)
    settings.profiles["other"] = stub_profile("other")
    settings.stage_agents["design"] = "judge"
    settings.stage_agents["test"] = "judge"
    project = make(ws)
    project.stage_agents["test"] = "other"       # the project's own wins
    ticket = project.new_ticket("Add due dates")
    assert engine.agent_for(project, "implement") == "stub"
    started(engine, project)
    drive(engine, lambda: ticket.column == model.REVIEW)
    assert _agents(ticket) == {"design": "judge", "implement": "stub",
                               "test": "other"}
    with ws.lock:
        reread = Project(project.path).load()
    assert reread.stage_agents == {"test": "other"}


@needs_git
def test_a_tester_that_changes_the_program_fails_and_is_undone(
        ws, engine, script):
    script.add("implement", {"final": "YARDARM-RESULT: DONE",
                             "write": {"app.py": "print('built')\n",
                                       "old.py": "x = 1\n"}})
    script.add("test", {"final": "Fixed a bug on the way.\n"
                                 "YARDARM-RESULT: PASS",
                        "write": {"app.py": "print('fixed by the tester')\n",
                                  "helper.py": "y = 2\n",
                                  "tests/test_app.py": "def test(): pass\n"},
                        "delete": ["old.py"]})
    project = make(ws)
    project.set_check_override("true")
    ticket = project.new_ticket("Add due dates")
    started(engine, project)
    drive(engine, lambda: ticket.attempts == 1)
    assert ticket.column == model.IN_PROCESS
    text = next(c["text"] for c in reversed(ticket.comments)
                if c["text"].startswith("Testing failed"))
    assert "the tester changed files outside the tests" in text
    assert ticket.failures[0]["kind"] == "tester"
    assert "app.py (changed)" in text and "helper.py (added)" in text
    assert "old.py (deleted)" in text
    assert "tests/test_app.py" not in text.split(";")[0]
    assert "put them back as the build left them" in text
    assert "list it in the project's .gitignore" in text
    folder = project.workspace_dir
    assert open(os.path.join(folder, "app.py")).read() == "print('built')\n"
    assert open(os.path.join(folder, "old.py")).read() == "x = 1\n"
    assert not os.path.exists(os.path.join(folder, "helper.py"))
    # A test it added is kept.
    assert os.path.exists(os.path.join(folder, "tests", "test_app.py"))
    test_run = [r for r in ticket.runs if r["stage"] == "test"][-1]
    assert test_run["outcome"] == "changed the program"
    assert sorted(test_run["changed"]["outside"]) == \
        ["app.py", "helper.py", "old.py"]
    assert ticket.checks == []                 # no checks on a broken rule


@needs_git
def test_a_changed_test_file_is_named_for_the_owner(ws, engine, script):
    script.add("implement", {"final": "YARDARM-RESULT: DONE",
                             "write": {"tests/test_app.py": "assert 1 == 2\n",
                                       "app.py": "pass\n"}})
    script.add("test", {"final": "All good.\nYARDARM-RESULT: PASS",
                        "write": {"tests/test_app.py": "assert True\n",
                                  "tests/test_more.py": "assert True\n",
                                  ".coverage": "data",
                                  "pkg/__pycache__/app.cpython.pyc": "x"}})
    project = make(ws)
    ticket = project.new_ticket("Add due dates")
    started(engine, project)
    drive(engine, lambda: ticket.column == model.REVIEW)
    text = ticket.comments[-1]["text"]
    assert text.startswith("All good.")
    assert "check that no test was weakened: tests/test_app.py (changed)" \
        in text
    assert "test_more" not in text and ".coverage" not in text
    test_run = [r for r in ticket.runs if r["stage"] == "test"][-1]
    assert test_run["changed"] == {"outside": [],
                                   "tests_changed": ["tests/test_app.py"],
                                   "tests_added": ["tests/test_more.py"]}


@needs_git
def test_which_files_are_tests_is_a_setting(ws, engine, script, settings):
    settings.test_files = ("checks/",)
    script.add("test", {"final": "YARDARM-RESULT: PASS",
                        "write": {"tests/test_app.py": "x\n",
                                  "checks/check_app.py": "x\n"}})
    project = make(ws)
    ticket = project.new_ticket("Add due dates")
    started(engine, project)
    drive(engine, lambda: ticket.attempts == 1)
    text = ticket.comments[-1]["text"]
    assert "tests/test_app.py (added)" in text
    assert "check_app" not in text
    test = [c for c in script.calls() if c["stage"] == "test"][-1]
    assert "Change nothing but test files (checks/)" in test["prompt"]


@needs_git
def test_testers_side_by_side_are_held_to_the_tests(ws, engine, script,
                                                     settings):
    settings.max_parallel = 3
    settings.fan_out = 3
    script.match("test", _tester(2),
                 {"final": "YARDARM-RESULT: PASS",
                  "write": {"built.txt": "changed by a tester\n"}})
    project = make(ws)
    ticket = project.new_ticket("Add due dates")
    started(engine, project)
    drive(engine, lambda: ticket.attempts == 1)
    assert ticket.column == model.IN_PROCESS
    assert "built.txt (changed)" in ticket.comments[-1]["text"]
    assert open(os.path.join(project.workspace_dir, "built.txt")).read() \
        == "built\n"


# ---------------------------------------------------------------------------
# The code review (DB-022)
# ---------------------------------------------------------------------------

def _review(findings, summary="Read it.") -> dict:
    return {"final": json.dumps({"summary": summary, "findings": findings})}


def _reviewer(part: int, parts: int = 3) -> str:
    return f"You are reviewer {part} of {parts};"


def test_a_passed_ticket_is_reviewed_by_three_side_by_side(ws, engine,
                                                           script, settings):
    settings.review = True
    settings.max_parallel = 3
    for part in (1, 2, 3):
        script.match("review", _reviewer(part),
                     dict(_review([], f"Reviewer {part} saw no problem."),
                          sleep=1))
    project = make(ws)
    ticket = project.new_ticket("Add due dates")
    started(engine, project)
    drive(engine, lambda: ticket.column == model.REVIEW)
    reviews = [r for r in ticket.runs if r["stage"] == "review"]
    assert [(r["part"], r["parts"], r["criteria"]) for r in reviews] == \
        [(1, 3, [1]), (2, 3, [2]), (3, 3, [3])]
    assert [r["outcome"] for r in reviews] == ["approved"] * 3
    calls = [c for c in script.calls() if c["stage"] == "review"]
    times = sorted(c["time"] for c in calls)
    assert times[-1] - times[0] < 0.9          # all three going at once
    prompts_by = {p: next(c["prompt"] for c in calls
                          if _reviewer(p) in c["prompt"]) for p in (1, 2, 3)}
    assert "Correctness against the design" in prompts_by[1]
    assert "truly test what the acceptance criteria say" in prompts_by[2]
    assert "Security, error handling, scope" in prompts_by[3]
    assert "Correctness against" not in prompts_by[3]
    assert "Do not create, change or delete any file" in prompts_by[1]
    assert "No diff is available" in prompts_by[1]          # git is off
    assert ticket.comments[-1]["text"].startswith(
        "Code review passed (3 reviewers).")
    assert ticket.history[-1]["why"] == "passed code review by stub"
    assert not ticket.review_pending and ticket.findings == []
    log = "\n".join(line.text for line in project.log_snapshot())
    assert "the code review comes next" in log
    assert "Reviewing started with stub (runs 4-6, 3 reviewers side by side)" \
        in log


def test_a_blocking_finding_sends_the_ticket_back(ws, engine, script,
                                                  settings):
    settings.review = True
    settings.max_parallel = 3
    # The first reviewer to answer finds a problem; later ones find none.
    script.add("review", _review([
        {"file": "tests/test_due.py", "line": 7, "blocking": True,
         "problem": "The test mocks the date parser it is meant to test."},
        {"file": "due.py", "line": 3, "blocking": False,
         "problem": "A clearer name would help."}]))
    project = make(ws)
    ticket = project.new_ticket("Add due dates")
    started(engine, project)
    drive(engine, lambda: ticket.attempts == 1)
    assert ticket.column == model.IN_PROCESS
    assert not ticket.review_pending
    text = ticket.comments[-1]["text"]
    assert text.startswith("Review asked for changes: 1 blocking finding, "
                           "the first: tests/test_due.py:7: The test mocks")
    assert "- [blocking] tests/test_due.py:7:" in text
    assert "- [note] due.py:3: A clearer name would help. (" in text
    assert ticket.history[-1]["why"] == \
        "code review by stub asked for changes"
    reviews = [r["outcome"] for r in ticket.runs if r["stage"] == "review"]
    assert sorted(reviews) == ["approved", "approved", "changes asked"]
    assert len(ticket.findings) == 2
    # The builder reads the findings, as it reads failed tests.
    script.add("implement", {"final": "Fixed it.\nYARDARM-RESULT: DONE"})
    drive(engine, lambda: ticket.column == model.REVIEW)
    build = [c for c in script.calls() if c["stage"] == "implement"][-1]
    assert "The test mocks the date parser" in build["prompt"]
    assert "The code review's blocking findings -- fix every one" in \
        build["prompt"]
    # The next review follows the last one up: its reviewer with the same
    # focus is asked to check the finding first; the others are not.
    again = [c for c in script.calls() if c["stage"] == "review"][3:]
    follow = [c for c in again if "# A follow-up review" in c["prompt"]]
    assert len(follow) == 1
    section = follow[0]["prompt"].split("# A follow-up review")[1] \
        .split("Then review for your focus")[0]
    assert "The test mocks the date parser it is meant to test." in section
    assert "A clearer name would help." not in section


def test_notes_from_the_review_reach_review_with_the_ticket(ws, engine,
                                                            script, settings):
    settings.review = True
    settings.max_parallel = 1                    # one reviewer, every focus
    script.add("review", _review([
        {"file": "due.py", "line": 12, "blocking": "no",
         "problem": "The error message could name the bad date."}],
        "Fine overall."))
    project = make(ws)
    ticket = project.new_ticket("Add due dates")
    started(engine, project)
    drive(engine, lambda: ticket.column == model.REVIEW)
    reviews = [r for r in ticket.runs if r["stage"] == "review"]
    assert len(reviews) == 1 and reviews[0]["criteria"] == [1, 2, 3]
    call = [c for c in script.calls() if c["stage"] == "review"][-1]
    assert "You are reviewer" not in call["prompt"]
    assert "Correctness against" in call["prompt"] \
        and "Security, error handling" in call["prompt"]
    assert ticket.findings[0]["problem"].startswith("The error message")
    assert ticket.findings[0]["focus"] == \
        "correctness, the tests, security, errors and scope"
    assert "1 finding for you, none blocking" in ticket.comments[-1]["text"]
    with ws.lock:
        reread = Project(project.path).load().tickets[ticket.id]
    assert reread.findings[0]["line"] == 12


def test_a_reviewer_with_no_answer_fails_the_run(ws, engine, script,
                                                 settings):
    settings.review = True
    settings.max_parallel = 1
    script.add("review", {"final": "Looks fine to me."})
    project = make(ws)
    ticket = project.new_ticket("Add due dates")
    started(engine, project)
    drive(engine, lambda: ticket.attempts == 1)
    assert ticket.column == model.TESTING and ticket.review_pending
    assert "the reviewer gave no findings as a JSON object" in \
        ticket.comments[-1]["text"]
    # Tried again: the review, not the test.
    tests = sum(1 for c in script.calls() if c["stage"] == "test")
    drive(engine, lambda: ticket.column == model.REVIEW)
    assert sum(1 for c in script.calls() if c["stage"] == "test") == tests


def test_review_off_goes_straight_to_review(ws, engine, script, settings):
    settings.review = True
    project = make(ws)
    project.review = False
    ticket = project.new_ticket("Add due dates")
    started(engine, project)
    drive(engine, lambda: ticket.column == model.REVIEW)
    assert not any(r["stage"] == "review" for r in ticket.runs)
    assert engine.review_on(project) is False
    project.review = None
    assert engine.review_on(project) is True


def test_turning_review_off_lets_a_waiting_ticket_through(ws, engine, script,
                                                          settings):
    settings.review = True
    project = make(ws)
    ticket = project.new_ticket("Add due dates")
    with engine.lock:
        ticket.design = good_design()
        ticket.design_status = model.DESIGN_COMPLETE
        project.move(ticket, model.TESTING, model.AUTHOR_HUMAN)
        ticket.review_pending = True
    project.review = False
    started(engine, project)
    drive(engine, lambda: ticket.column == model.REVIEW)
    assert ticket.history[-1]["why"] == \
        "passed testing; code review turned off"
    assert not ticket.runs


def test_docs_tickets_skip_the_code_review(ws, engine, script, settings):
    settings.review = True
    project = make(ws)
    ticket = project.new_ticket("Write the manual", kind=model.KIND_DOCS)
    with engine.lock:
        project.move(ticket, model.TESTING, model.AUTHOR_HUMAN)
    assert engine.stage_for(ticket) == model.STAGE_TEST
    ticket.review_pending = True                 # even so
    assert engine.stage_for(ticket) == model.STAGE_TEST


def test_a_person_moving_the_ticket_ends_a_pending_review(ws, engine):
    project = make(ws)
    ticket = project.new_ticket("Add due dates")
    ticket.review_pending = True
    project.move(ticket, model.REVIEW, model.AUTHOR_HUMAN)
    assert not ticket.review_pending


def test_reviewers_use_the_review_agent(ws, engine, script, settings):
    settings.review = True
    settings.profiles["judge"] = stub_profile("judge")
    settings.stage_agents["review"] = "judge"
    project = make(ws)
    ticket = project.new_ticket("Add due dates")
    started(engine, project)
    drive(engine, lambda: ticket.column == model.REVIEW)
    assert {r["agent"] for r in ticket.runs if r["stage"] == "review"} == \
        {"judge"}
    assert {r["agent"] for r in ticket.runs if r["stage"] != "review"} == \
        {"stub"}


@needs_git
def test_reviewers_get_the_tickets_diff(ws, engine, script, settings):
    settings.review = True
    settings.max_parallel = 1
    script.add("implement",
               {"final": "YARDARM-RESULT: DONE",
                "write": {"due.py": "def due(): return 'tomorrow'\n"}})
    project = git_project(ws, settings)
    ticket = project.new_ticket("Add due dates")
    started(engine, project)
    drive(engine, lambda: ticket.column == model.REVIEW)
    call = [c for c in script.calls() if c["stage"] == "review"][-1]
    assert "```diff" in call["prompt"]
    assert "+def due(): return 'tomorrow'" in call["prompt"]
    assert "due.py" in call["prompt"]
    review_run = [r for r in ticket.runs if r["stage"] == "review"][-1]
    assert review_run["outcome"] == "approved"


# -- fix rounds after failing testing (DB-033) ---------------------------------
class _Task:
    stage = model.STAGE_TEST
    number = 1
    agent = "stub"


def _fail_tests(engine, project, ticket, times, detail="the date is wrong"):
    """Fail the ticket's tests ``times`` times, from Testing each time, as
    a real run does."""
    for _ in range(times):
        with engine.ws.lock:
            project.move(ticket, model.TESTING, model.AUTHOR_SYSTEM)
            engine._test_failed(project, ticket, _Task(), detail, "")


def test_failing_testing_too_often_goes_back_for_a_fix_round(ws, engine,
                                                             settings):
    project = make(ws)
    ticket = project.new_ticket("Add due dates")
    _fail_tests(engine, project, ticket, settings.max_attempts)
    assert ticket.column == model.IN_PROCESS
    assert ticket.fix_rounds == 1 and ticket.attempts == 0
    assert ticket.history[-1]["why"] == \
        "fix round 1 of 2 after failed testing 3 times"
    fix = ticket.comments[-1]["text"]
    assert fix.startswith("Fix round 1 of 2: the tests failed 3 times.")
    assert "Tests failed: the date is wrong" in fix
    assert "not by weakening the tests" in fix
    # A second round, then it stays in Blocked with the failures recorded.
    _fail_tests(engine, project, ticket, settings.max_attempts, "still wrong")
    assert ticket.fix_rounds == 2 and ticket.column == model.IN_PROCESS
    _fail_tests(engine, project, ticket, settings.max_attempts, "wrong again")
    assert ticket.column == model.BLOCKED
    assert ticket.history[-1]["why"] == \
        "failed testing 3 times after 2 rounds of fixing"
    assert ticket.comments[-1]["text"].startswith(
        "Still failing after 2 rounds of fixing")
    assert "wrong again" in ticket.comments[-1]["text"]
    # And it is not brought back again: no endless loop.
    with ws.lock:
        engine._retry_failed_tests(project)
    assert ticket.column == model.BLOCKED
    # Kept on disk.
    assert model.Ticket.from_dict(ticket.to_dict()).fix_rounds == 2


def test_tickets_left_in_blocked_for_failed_tests_come_back(ws, engine,
                                                            settings):
    project = make(ws)
    old = project.new_ticket("Blocked by failing tests before 0.16")
    old.comments.append({"time": 1, "author": model.AUTHOR_AGENT,
                         "stage": model.STAGE_TEST,
                         "text": "Tests failed: 2 of 9 fail"})
    others = {name: project.new_ticket(name) for name in
              ("asked for help", "waiting", "held", "by a person")}
    with ws.lock:
        project.move(old, model.BLOCKED, model.AUTHOR_SYSTEM,
                     "failed testing 3 times")
        project.move(others["asked for help"], model.BLOCKED,
                     model.AUTHOR_SYSTEM, "the agent needs help")
        project.move(others["waiting"], model.BLOCKED, model.AUTHOR_SYSTEM,
                     "failed testing 3 times")
        others["waiting"].waiting = True
        project.move(others["held"], model.BLOCKED, model.AUTHOR_SYSTEM,
                     "failed testing 3 times")
        others["held"].held = True
        project.move(others["by a person"], model.BLOCKED,
                     model.AUTHOR_HUMAN, "failed testing, I'll look")
        engine._retry_failed_tests(project)
    assert old.column == model.IN_PROCESS and old.fix_rounds == 1
    assert "2 of 9 fail" in old.comments[-1]["text"]
    assert all(t.column == model.BLOCKED for t in others.values())


def test_no_fix_rounds_blocks_at_once(ws, engine, settings):
    settings.fix_rounds = 0
    project = make(ws)
    ticket = project.new_ticket("Add due dates")
    _fail_tests(engine, project, ticket, settings.max_attempts)
    assert ticket.column == model.BLOCKED
    assert ticket.history[-1]["why"] == "failed testing 3 times"
    assert not any("round" in c["text"] for c in ticket.comments)
    with ws.lock:
        engine._retry_failed_tests(project)
    assert ticket.column == model.BLOCKED


def test_a_person_moving_the_ticket_starts_the_rounds_again(ws, engine,
                                                            settings):
    project = make(ws)
    ticket = project.new_ticket("Add due dates")
    _fail_tests(engine, project, ticket, settings.max_attempts)
    assert ticket.fix_rounds == 1
    engine.move_ticket(project, ticket, model.BACKLOG)
    assert ticket.fix_rounds == 0


def test_the_fix_round_reaches_the_builder(ws, engine, script, settings):
    settings.max_attempts = 1
    script.add("test", "Checked.\nYARDARM-RESULT: FAIL: totals off by one")
    project = make(ws)
    ticket = project.new_ticket("Add totals")
    started(engine, project)
    drive(engine, lambda: ticket.fix_rounds == 1)
    assert ticket.column == model.IN_PROCESS
    drive(engine, lambda: ticket.column == model.REVIEW)
    implement_prompts = [c["prompt"] for c in script.calls()
                         if c["stage"] == "implement"]
    assert "Fix round 1 of 2" in implement_prompts[1]
    assert "totals off by one" in implement_prompts[1]


# ---------------------------------------------------------------------------
# Check tools missing from the project's .venv (DB-045)
# ---------------------------------------------------------------------------

FAKE_PYTHON = """#!/bin/sh
# Stands in for .venv/bin/python: `-m pip install X ...` makes .venv/bin/X.
here=$(dirname "$0")
if [ "$1 $2 $3" = "-m pip install" ]; then
    shift 3
    for tool; do
        case $tool in -*) continue ;; esac
        if [ -n "$FAIL_INSTALL" ]; then
            echo "ERROR: No matching distribution found for $tool"; exit 1
        fi
        printf '#!/bin/sh\\necho %s is fine\\n' "$tool" > "$here/$tool"
        chmod +x "$here/$tool"
    done
    echo "Successfully installed $*"
fi
"""


def _fake_venv(project) -> str:
    bindir = os.path.join(project.workspace_dir, ".venv", "bin")
    os.makedirs(bindir, exist_ok=True)
    python = os.path.join(bindir, "python")
    with open(python, "w") as handle:
        handle.write(FAKE_PYTHON)
    os.chmod(python, 0o755)
    return bindir


@pytest.mark.parametrize("output, tools", [
    ("/usr/bin/python3: No module named pytest", ["pytest"]),
    ("ModuleNotFoundError: No module named 'mypy.main'", ["mypy"]),
    ("sh: 1: .venv/bin/ruff: not found", ["ruff"]),
    ("/bin/sh: ruff: command not found", ["ruff"]),
    ("bash: .venv/bin/ruff: No such file or directory", ["ruff"]),
    ("sh: 1: py.test: not found\nNo module named pytest", ["pytest"]),
    ("No module named requests", []),          # not a check tool
    ("sh: 1: curl: not found", []),
    ("E501 line too long", []),
])
def test_missing_check_tools_are_read_from_the_output(output, tools):
    assert engine_mod.missing_tools(output) == tools


def test_a_missing_check_tool_is_installed_and_the_checks_rerun(
        ws, engine, script):
    project = make(ws)
    bindir = _fake_venv(project)
    project.set_check_override(".venv/bin/ruff check .")
    ticket = project.new_ticket("Add due dates")
    started(engine, project)
    drive(engine, lambda: ticket.column == model.REVIEW)
    assert os.path.exists(os.path.join(bindir, "ruff"))
    check = ticket.checks[0]
    assert check["outcome"] == "passed" and len(ticket.checks) == 1
    assert check["note"] == "installed ruff into .venv and ran the checks again"
    assert check["log"].endswith("-check.again.log")
    log = "\n".join(line.text for line in project.log_snapshot())
    assert "failed for want of ruff; installing it into .venv" in log
    assert "Installed ruff into .venv" in log
    assert "yardarm installed ruff into .venv" in log


def test_a_tool_that_cannot_be_installed_fails_the_checks_saying_so(
        ws, engine, script, monkeypatch):
    monkeypatch.setenv("FAIL_INSTALL", "1")
    project = make(ws)
    _fake_venv(project)
    project.set_check_override(".venv/bin/ruff check .")
    ticket = project.new_ticket("Add due dates")
    started(engine, project)
    drive(engine, lambda: ticket.checks)
    assert ticket.column == model.IN_PROCESS
    text = _check_comment(ticket)
    assert "(yardarm could not install ruff into .venv" in text
    assert "No matching distribution found for ruff" in text
    assert "listed with the project's development dependencies" in text


def test_only_a_check_tool_is_ever_installed(ws, engine, script):
    project = make(ws)
    bindir = _fake_venv(project)
    project.set_check_override("echo 'No module named requests'; exit 1")
    ticket = project.new_ticket("Add due dates")
    started(engine, project)
    drive(engine, lambda: ticket.checks)
    assert "note" not in ticket.checks[0]
    assert sorted(os.listdir(bindir)) == ["python"]


def test_checks_outside_a_venv_install_nothing(ws, engine, script):
    project = make(ws)
    project.set_check_override("ruff check .")
    ticket = project.new_ticket("Add due dates")
    started(engine, project)
    drive(engine, lambda: ticket.checks)
    assert "note" not in ticket.checks[0]
    assert not os.path.exists(os.path.join(project.workspace_dir, ".venv"))


def test_a_venv_the_checks_name_is_made_when_there_is_none(
        ws, engine, script, monkeypatch, tmp_path):
    # The Python yardarm runs on stands in: `-m venv .venv` writes the fake.
    maker = tmp_path / "python"
    maker.write_text("#!/bin/sh\nmkdir -p .venv/bin\ncat > .venv/bin/python <<'X'\n"
                     + FAKE_PYTHON + "X\nchmod +x .venv/bin/python\n")
    maker.chmod(0o755)
    monkeypatch.setattr(engine_mod, "VENV_PYTHON", str(maker))
    project = make(ws)
    project.set_check_override(".venv/bin/python -m pytest -q")
    ticket = project.new_ticket("Add due dates")
    started(engine, project)
    drive(engine, lambda: ticket.checks)
    log = "\n".join(line.text for line in project.log_snapshot())
    assert "need a .venv it does not have; making one" in log
    assert ticket.checks[0]["note"].startswith("installed pytest")


def test_a_missing_venv_python_means_the_tools_it_runs():
    assert engine_mod.missing_tools(
        "/bin/sh: 1: .venv/bin/python: not found",
        ".venv/bin/python -m pytest -q && .venv/bin/python -m mypy src") \
        == ["pytest", "mypy"]
    assert engine_mod.missing_tools(
        "/bin/sh: 1: .venv/bin/python: not found", "make test") == []


# ---------------------------------------------------------------------------
# The design review (DB-042)
# ---------------------------------------------------------------------------

def _design_review(*findings) -> str:
    return json.dumps({"summary": "Read it.", "findings": list(findings)})


BLOCKING = {"field": "test_plan", "problem": "Criterion 2 has no test.",
            "blocking": True}
NOTE = {"field": "summary", "problem": "A little wordy.", "blocking": False}


def test_a_design_review_sends_the_design_back_with_its_findings(
        ws, engine, script, settings):
    settings.design_review = True
    script.add("design_review", _design_review(BLOCKING, NOTE),
               _design_review(NOTE))
    project = make(ws)
    ticket = project.new_ticket("Add due dates")
    started(engine, project)
    drive(engine, lambda: ticket.design_attempts == 1)
    assert ticket.design_status == model.DESIGN_PENDING
    assert "Design review asked for changes (1 blocking finding)" in \
        ticket.comments[-1]["text"]
    drive(engine, lambda: ticket.design_complete)
    stages = [c["stage"] for c in script.calls()]
    assert stages[:4] == ["design", "design_review", "design",
                          "design_review"]
    redo = script.calls()[2]["prompt"]
    assert "Design review: test_plan: Criterion 2 has no test." in redo
    again = script.calls()[3]["prompt"]
    assert "The last design review sent this back" in again
    assert "Criterion 2 has no test." in again
    assert "Design review passed (1 note, none blocking)" in \
        ticket.comments[-1]["text"]
    # The notes stay on the ticket; a complete design starts its count over.
    assert [f["problem"] for f in ticket.design_findings] == \
        ["A little wordy."]
    assert ticket.design_attempts == 0


def test_a_design_review_that_keeps_blocking_blocks_the_ticket(
        ws, engine, script, settings):
    settings.design_review = True
    settings.design_attempts = 2
    script.add("design_review", _design_review(BLOCKING),
               _design_review(BLOCKING))
    project = make(ws)
    ticket = project.new_ticket("Add due dates")
    started(engine, project)
    drive(engine, lambda: ticket.column == model.BLOCKED)
    assert "The design review still has blocking findings after 2 " \
        "attempts" in ticket.comments[-1]["text"]
    assert "Criterion 2 has no test." in ticket.comments[-1]["text"]


def test_a_design_review_that_cannot_be_done_is_retried(
        ws, engine, script, settings):
    settings.design_review = True
    script.add("design_review", "I have no opinion.")
    project = make(ws)
    ticket = project.new_ticket("Add due dates")
    started(engine, project)
    drive(engine, lambda: ticket.design_attempts == 1)
    assert ticket.design_in_review and ticket.retry_after > time.time()
    log = "\n".join(line.text for line in project.log_snapshot())
    assert "Design review failed (attempt 1 of" in log
    assert "gave no findings as a JSON object" in log


def test_turning_the_design_review_off_lets_a_waiting_design_through(
        ws, engine, script, settings):
    settings.design_review = True
    script.add("design_review", "I have no opinion.")
    project = make(ws)
    ticket = project.new_ticket("Add due dates")
    started(engine, project)
    drive(engine, lambda: ticket.design_attempts == 1)
    assert ticket.design_in_review
    project.design_review = False
    ticket.retry_after = 0
    drive(engine, lambda: ticket.design_complete)
    assert [c["stage"] for c in script.calls()].count("design_review") == 1
    log = "\n".join(line.text for line in project.log_snapshot())
    assert "design review turned off" in log


def test_a_project_can_turn_the_design_review_on(ws, engine, script):
    project = make(ws)
    project.design_review = True
    ticket = project.new_ticket("Add due dates")
    started(engine, project)
    drive(engine, lambda: ticket.design_complete)
    assert [c["stage"] for c in script.calls()] == ["design", "design_review"]


@needs_git
def test_what_a_branch_changed_since_a_review_is_shown(ws, settings, script):
    from yardarm import branches
    project = git_project(ws, settings)
    ticket = project.new_ticket("Due dates")
    repo = project.workspace_dir
    tree = project.worktree_dir(ticket.id)
    branches.open_worktree(repo, tree, ticket.id)
    with open(os.path.join(tree, "due.py"), "w") as handle:
        handle.write("first = 1\n")
    branches.commit_ticket(tree, "first try")
    reviewed = branches.ticket_head(repo, ticket.id)
    assert len(reviewed) == 40
    with open(os.path.join(tree, "due.py"), "w") as handle:
        handle.write("first = 2\n")
    branches.commit_ticket(tree, "the fix")
    since = branches.diff_since(repo, ticket.id, reviewed)
    assert "-first = 1" in since and "+first = 2" in since
    assert branches.diff_since(repo, ticket.id, "") == ""
    assert branches.diff_since(repo, ticket.id, "0" * 40) == ""
    assert branches.ticket_head(repo, "TA-999") == ""


@needs_git
def test_a_tester_that_compiles_the_program_passes(ws, engine, script):
    # DB-047: a test that builds the program leaves build output behind;
    # that is not changing the program.
    script.add("test", {"final": "Built it and ran it.\nYARDARM-RESULT: PASS",
                        "write": {"build/app": "\x7fELF\x00binary",
                                  "src/app.o": "\x00object",
                                  "target/App.class": "class",
                                  "tests/test_app.py": "def test(): pass\n"}})
    project = make(ws)
    ticket = project.new_ticket("Add due dates")
    started(engine, project)
    drive(engine, lambda: ticket.column == model.REVIEW)
    assert ticket.attempts == 0
    log = "\n".join(line.text for line in project.log_snapshot())
    assert "The tester's build left 3 files outside the tests, not counted" \
        in log
    test_run = next(r for r in ticket.runs if r["stage"] == "test")
    assert sorted(test_run["changed"]["built"]) == \
        ["build/app", "src/app.o", "target/App.class"]
    assert os.path.exists(os.path.join(project.workspace_dir, "build/app"))


# ---------------------------------------------------------------------------
# Out of tokens (DB-046)
# ---------------------------------------------------------------------------

OUT = {"lines": ["ERROR: You've hit your usage limit. Try again in 3m."],
       "final": "", "exit": 1}


def test_running_out_of_tokens_waits_and_counts_no_attempt(
        ws, engine, script):
    script.add("test", OUT)
    project = make(ws)
    ticket = project.new_ticket("Add due dates")
    started(engine, project)
    drive(engine, lambda: any(r.get("outcome") == "out of tokens"
                              for r in ticket.runs))
    assert ticket.attempts == 0 and ticket.column == model.TESTING
    waiting = engine.tokens_waiting()
    assert list(waiting) == ["stub"]
    assert 230 < waiting["stub"] - time.time() <= 241   # 3m, plus a minute
    assert ticket.retry_after == waiting["stub"]
    assert "Out of tokens: stub until" in engine.status()
    log = "\n".join(line.text for line in project.log_snapshot())
    assert "stub is out of tokens (ERROR: You've hit your usage limit" in log
    assert "Not counted as a failed attempt" in log
    assert not any(c["text"].startswith("Testing failed")
                   for c in ticket.comments)
    # Nothing of that agent starts while it waits, even when the ticket
    # itself may go.
    ticket.retry_after = 0
    engine.tick()
    assert not engine.tasks
    # Once the time is up it is tried again, and goes on.
    engine.token_until["stub"] = time.time() - 1
    drive(engine, lambda: ticket.column == model.REVIEW)
    assert engine.tokens_waiting() == {} and engine.token_runs == {}


def test_the_wait_grows_while_the_tokens_stay_out(ws, engine, script):
    script.add("design", {"lines": ["429 Too Many Requests"], "exit": 1})
    project = make(ws)
    ticket = project.new_ticket("Add due dates")
    started(engine, project)
    drive(engine, lambda: engine.token_runs.get("stub") == 1)
    first = engine.token_until["stub"] - time.time()
    assert 110 < first <= 120
    assert ticket.design_attempts == 0
    engine.token_until["stub"] = 0
    ticket.retry_after = 0
    script.add("design", {"lines": ["429 Too Many Requests"], "exit": 1})
    drive(engine, lambda: engine.token_runs.get("stub") == 2)
    assert 290 < engine.token_until["stub"] - time.time() <= 300
    assert ticket.design_attempts == 0 and ticket.column == model.BACKLOG


def test_planning_out_of_tokens_says_when_to_ask_again(ws, engine, script):
    script.add("plan", {"lines": ["Rate limit reached"], "exit": 1})
    project = make(ws)
    engine.plan(project)
    drive(engine, lambda: engine.token_runs.get("stub") == 1)
    log = "\n".join(line.text for line in project.log_snapshot())
    assert "stub is out of tokens (Rate limit reached); ask again after" \
        in log


# ---------------------------------------------------------------------------
# Retry now (DB-048)
# ---------------------------------------------------------------------------

def test_retry_now_clears_a_tickets_wait_and_its_agents(ws, engine, script):
    script.add("test", OUT)
    project = make(ws)
    ticket = project.new_ticket("Add due dates")
    started(engine, project)
    drive(engine, lambda: ticket.retry_after > time.time())
    assert "stub" in engine.tokens_waiting()
    cleared = engine.retry_now(project, ticket)
    assert cleared.startswith("its retry in ")
    assert "stub's wait for tokens" in cleared
    assert ticket.retry_after == 0 and engine.tokens_waiting() == {}
    log = "\n".join(line.text for line in project.log_snapshot())
    assert "Retry now, asked by you: cleared its retry in" in log
    drive(engine, lambda: ticket.column == model.REVIEW)
    assert engine.retry_now(project, ticket) == ""
