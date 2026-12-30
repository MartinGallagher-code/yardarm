# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Martin J. Gallagher
"""The start check (DB-050): the run command tried as a person runs it."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import threading

import pytest

from yardarm import model, prompts, startcheck

needs_git = pytest.mark.skipif(shutil.which("git") is None,
                               reason="git is not installed")


def _tree(root, files):
    for name, text in files.items():
        path = os.path.join(root, name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(text)


# -- the clean copy -----------------------------------------------------------------
@needs_git
def test_the_copy_is_the_files_as_merged(tmp_path):
    src = tmp_path / "src"
    _tree(str(src), {"app.py": "print(1)\n", ".gitignore": ".venv/\nbuild/\n",
                     "lib/util.py": "x = 1\n"})
    subprocess.run(["git", "init", "-q", str(src)], check=True)
    subprocess.run(["git", "-C", str(src), "add", "."], check=True)
    _tree(str(src), {"new.py": "new\n",                      # untracked
                     ".venv/bin/python": "hand-made\n",       # ignored
                     "build/out.txt": "built\n"})
    os.remove(src / "lib" / "util.py")                       # deleted
    dest = tmp_path / "dest"
    assert startcheck.clean_copy(str(src), str(dest)) == 3
    assert sorted(os.listdir(dest)) == [".gitignore", "app.py", "new.py"]


def test_without_git_the_setup_folders_are_left_out(tmp_path):
    src = tmp_path / "src"
    _tree(str(src), {"app.py": "1", "node_modules/x/index.js": "x",
                     ".venv/bin/python": "x", "src/main.py": "2",
                     "__pycache__/a.pyc": "x"})
    dest = tmp_path / "dest"
    startcheck.clean_copy(str(src), str(dest))
    found = sorted(os.path.relpath(os.path.join(top, f), dest)
                   for top, _, files in os.walk(dest) for f in files)
    assert found == ["app.py", os.path.join("src", "main.py")]


# -- running it ---------------------------------------------------------------------
def _run(tmp_path, command, **kwargs):
    log = str(tmp_path / "runs" / "01-start.log")
    return startcheck.run(command, str(tmp_path), log, **kwargs), log


def test_a_program_that_ends_well_passes(tmp_path):
    result, log = _run(tmp_path, "echo The answer is 4")
    assert result.ok and result.how == "exited 0"
    assert result.exit_code == 0
    assert "The answer is 4" in result.output
    text = open(log, encoding="utf-8").read()
    assert "# command: echo The answer is 4" in text
    assert "The answer is 4" in text and "# exited 0" in text


def test_a_failing_program_fails_with_its_output(tmp_path):
    result, _ = _run(tmp_path, "echo 'ERROR: no setup.py' >&2; exit 1")
    assert not result.ok and result.how == "exited 1"
    assert result.tail() == ["ERROR: no setup.py"]
    result, _ = _run(tmp_path, "no-such-program-here")
    assert not result.ok and result.how == "exited 127"


def test_a_program_that_keeps_running_quietly_passes(tmp_path):
    result, _ = _run(tmp_path, "echo listening; read answer", quiet=1.5)
    assert result.ok and result.how == "kept running"
    assert result.exit_code is None
    assert "listening" in result.output


def test_a_program_still_busy_at_the_limit_fails(tmp_path):
    busy = f"{sys.executable} -c \"import time\nwhile True: print('.', " \
           f"flush=True); time.sleep(0.2)\""
    result, _ = _run(tmp_path, busy, minutes=0.05, quiet=2)
    assert not result.ok
    assert result.how.startswith("was still busy after")


def test_a_screen_program_gets_a_terminal(tmp_path):
    _tree(str(tmp_path), {"tui.py": (
        "import curses, time\nw = curses.initscr()\nw.addstr(0, 0, 'hi')\n"
        "w.refresh()\ntime.sleep(20)\ncurses.endwin()\n")})
    result, _ = _run(tmp_path, f"{sys.executable} tui.py", quiet=1.5)
    assert result.ok, result.output
    assert result.how == "kept running"


def test_it_can_be_stopped(tmp_path):
    cancel = threading.Event()
    timer = threading.Timer(0.5, cancel.set)
    timer.start()
    result, _ = _run(tmp_path, "while true; do echo .; sleep 0.1; done",
                     cancel=cancel)
    assert result.cancelled and not result.ok


def test_what_only_works_with_hand_made_setup_fails(tmp_path):
    """The program needs a .venv the agent made by hand, which is not
    part of the project: on a clean copy it does not start."""
    src = tmp_path / "src"
    _tree(str(src), {"app.sh": "test -x .venv/bin/simple || "
                               "{ echo '.venv/bin/simple: not found'; "
                               "exit 127; }\n",
                     ".venv/bin/simple": "#!/bin/sh\necho 4\n"})
    os.chmod(src / ".venv" / "bin" / "simple", 0o755)
    result = startcheck.check("sh app.sh", str(src),
                              str(tmp_path / "start.log"))
    assert not result.ok and result.how == "exited 127"
    assert not os.path.exists(tmp_path / "src-copy")


# -- in the engine ---------------------------------------------------------------------
def test_a_ticket_whose_program_does_not_start_goes_back(ws, engine, script,
                                                         settings):
    from test_engine import drive, make, started
    settings.start_check = True
    settings.start_quiet_seconds = 2
    script.add("implement",
               {"final": "Built it.\nYARDARM-RUN: echo 'Traceback: boom' && "
                         "exit 1\nYARDARM-RESULT: DONE"},
               {"final": "Fixed it.\nYARDARM-RUN: echo The answer is 4\n"
                         "YARDARM-RESULT: DONE"})
    project = make(ws)
    ticket = project.new_ticket("Print the answer")
    started(engine, project)
    drive(engine, lambda: ticket.attempts == 1, steps=60)
    assert ticket.column == model.IN_PROCESS
    back = ticket.comments[-1]["text"]
    assert ticket.failures[0]["kind"] == "start"
    assert back.startswith("The program did not start: the tests and checks "
                           "passed, but the program does not start")
    assert "echo 'Traceback: boom' && exit 1" in back
    assert "exited 1" in back and "Traceback: boom" in back
    assert ticket.checks[-1]["kind"] == "start"
    assert ticket.checks[-1]["outcome"] == "failed"
    # Fixed, it starts, and the ticket goes on.
    drive(engine, lambda: ticket.column == model.REVIEW, steps=60)
    assert ticket.checks[-1]["outcome"] == "passed"
    assert ticket.checks[-1]["how"] == "exited 0"
    assert any("The program starts as a person starts it" in line.text
               for line in project.log_snapshot())
    # The build was told what yardarm does with its run line.
    builds = [c["prompt"] for c in script.calls()
              if c["stage"] == "implement"]
    assert "clean copy of the project's files" in builds[0]


def test_no_start_check_without_a_pass_or_a_run_command(ws, engine, script,
                                                        settings):
    from test_engine import drive, make, started
    settings.start_check = True
    script.add("test", "Checked.\nYARDARM-RESULT: FAIL: wrong")
    project = make(ws)
    ticket = project.new_ticket("Add totals")
    started(engine, project)
    drive(engine, lambda: ticket.attempts == 1)
    assert not any(c.get("kind") == "start" for c in ticket.checks)
    drive(engine, lambda: ticket.column == model.REVIEW, steps=60)
    assert any("No run command yet, so the program was not tried"
               in line.text for line in project.log_snapshot())
    assert not any(c.get("kind") == "start" for c in ticket.checks)


def test_the_prompt_and_the_ticket_screen(ws, engine, settings):
    from test_app import draw, project_with_board
    from yardarm.app import App
    from yardarm.views import TicketView
    from support import StubScreen
    assert "clean copy of the project's files" in prompts._how_to_run()
    app = App(StubScreen(), ws, engine, settings)
    project = project_with_board(app)
    ticket = project.new_ticket("Add totals")
    ticket.checks.append({"time": 1, "kind": "start",
                          "command": ".venv/bin/simple", "exit": 127,
                          "how": "exited 127", "seconds": 0.1,
                          "outcome": "failed", "after": "testing"})
    text = draw(app, TicketView(project, ticket.id), keys=[ord("G")])
    assert "Started it: .venv/bin/simple  exited 127" in text


@needs_git
def test_a_command_from_another_unmerged_ticket_is_not_tried(ws, engine,
                                                             script,
                                                             settings):
    """DB-061: two tickets built side by side; one gives a run command that
    only its own files support, and the other must not fail over it."""
    from test_engine import drive, started
    settings.git = settings.start_check = True
    settings.start_quiet_seconds = 2
    with ws.lock:
        project = ws.create_project("Todo", git=True)
    first = project.new_ticket("Add a script")
    second = project.new_ticket("Add notes")
    script.add("implement",
               {"final": "Built.\nYARDARM-RUN: sh new.sh\n"
                         "YARDARM-RESULT: DONE",
                "write": {"new.sh": "echo hello\n"}},
               {"final": "Built.\nYARDARM-RESULT: DONE",
                "write": {"main.py": "print('notes')\n"}})
    started(engine, project)
    drive(engine, lambda: first.column == model.REVIEW
          and second.column == model.REVIEW, steps=120)
    gave = first if first.run_command else second
    other = second if gave is first else first
    assert gave.run_command == project.run_command == "sh new.sh"
    assert gave.checks[-1]["command"] == "sh new.sh"
    assert gave.checks[-1]["outcome"] == "passed"
    assert other.attempts == 0
    assert [c["command"] for c in other.checks
            if c["kind"] == "start"] == ["python3 main.py"]
    # Merged, the command is the project's, and the other ticket's too once
    # its branch holds that work.
    engine.pause_project(project, stop_running=True)
    assert project.merged_run == ""
    engine.move_ticket(project, gave, model.DONE)
    assert gave.column == model.DONE and project.merged_run == "sh new.sh"
    engine.move_ticket(project, other, model.DONE)
    assert other.column == model.TESTING and other.run_base == "sh new.sh"
    engine.start_project(project)
    drive(engine, lambda: other.column == model.DONE, steps=120)
    assert other.checks[-1]["command"] == "sh new.sh"


def test_which_command_a_tickets_own_files_support(ws):
    """DB-061, one choice at a time."""
    from test_engine import make
    from yardarm import launch
    from yardarm.store import Project
    project = make(ws)
    done, mine, other = (project.new_ticket(t) for t in "abc")
    tree = project.worktree_dir(mine.id)
    os.makedirs(tree)

    def command():
        found = launch.resolve_ticket(project, mine, tree)
        return found and found.command

    project.set_run_command("run other", other.id)
    assert command() is None
    done.run_command = "run done"
    project.move(done, model.DONE, model.AUTHOR_HUMAN)
    project.merge_run_command(done)
    assert (project.run_command, project.run_from) == ("run done", done.id)
    project.set_run_command("run other", other.id)
    assert command() == "run done"
    again = Project(project.path).load()
    assert again.merged_run == "run done"
    # What its branch holds, not what has been merged since.
    mine.run_base = ""
    assert command() is None
    with open(os.path.join(tree, "main.py"), "w") as handle:
        handle.write("print(1)\n")
    assert command() == "python3 main.py"
    mine.run_command = "run mine"
    assert command() == "run mine"
    # The workspace runs what is merged; the owner's own command wins.
    here = project.workspace_dir
    assert launch.resolve_merged(project, here).command == "run done"
    project.set_run_override("run it my way")
    assert command() == "run it my way"
    assert launch.resolve_merged(project, here).command == "run it my way"
    # A project from before 0.24.1: the giver is all there is to go by.
    project.set_run_override("")
    project.run_merged = mine.run_command = ""
    mine.run_base = None
    assert command() == "python3 main.py"            # another ticket's
    project.run_from = mine.id
    assert command() == "run other"
    project.run_from = done.id
    assert project.merged_run == "run other"
