# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Martin J. Gallagher
"""How a project is started: the agent's DROPBUILD-RUN: line, the owner's
own command, and the guess from the files."""

from __future__ import annotations

import json
import os

import pytest

from dropbuild import launch, model, prompts
from dropbuild.store import Project

from test_engine import drive, make, settle, started


# ---------------------------------------------------------------------------
# Reading the line
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("line, command", [
    ("DROPBUILD-RUN: python3 todo.py", "python3 todo.py"),
    ("DROPBUILD-RUN: `npm start`", "npm start"),
    ("**DROPBUILD-RUN:** make run", "make run"),
    ("- DROPBUILD-RUN:   ./serve.sh --port 8000  ", "./serve.sh --port 8000"),
    ("DROPBUILD-RUN: NONE", ""),
    ("DROPBUILD-RUN: none -- nothing builds yet", ""),
    ("DROPBUILD-RUN:", ""),
])
def test_a_run_line_is_read(line, command):
    rest, found = prompts.parse_run(f"Did the work.\n{line}\n"
                                    "DROPBUILD-RESULT: DONE")
    assert found == command
    assert "DROPBUILD-RUN" not in rest
    assert prompts.parse_result(rest)[0] == "DONE"


def test_the_last_run_line_wins_and_none_is_none():
    rest, found = prompts.parse_run("DROPBUILD-RUN: old\nDROPBUILD-RUN: new\n")
    assert found == "new"
    assert prompts.parse_run("No line here.") == ("No line here.", None)


def test_a_run_line_after_the_result_does_not_spoil_it():
    rest, found = prompts.parse_run("All good.\nDROPBUILD-RESULT: FAIL: the "
                                    "date is wrong\nDROPBUILD-RUN: make run")
    assert found == "make run"
    assert prompts.parse_result(rest)[:2] == ("FAIL", "the date is wrong")


def test_build_and_test_prompts_ask_how_to_run_it():
    ticket = model.Ticket(id="TA-001", title="T")
    for build in (prompts.implement_prompt, prompts.test_prompt):
        assert prompts.RUN_MARK in build("Todo", "Reqs", ticket, [])
    text = prompts.launch_prompt("Todo", "Reqs")
    assert prompts.RUN_MARK in text and "Do not create" in text


# ---------------------------------------------------------------------------
# Guessing from the files
# ---------------------------------------------------------------------------

def put(directory, name, text=""):
    path = os.path.join(directory, name)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(text)


@pytest.mark.parametrize("files, command", [
    ({"Makefile": "build:\n\tcc x.c\nrun: build\n\t./a.out\n"}, "make run"),
    ({"package.json": json.dumps({"scripts": {"start": "node ."}})},
     "npm start"),
    ({"package.json": json.dumps({"scripts": {"dev": "vite"}})},
     "npm run dev"),
    ({"Cargo.toml": "[package]\n"}, "cargo run"),
    ({"go.mod": "module x\n"}, "go run ."),
    ({"manage.py": ""}, "python3 manage.py runserver"),
    ({"__main__.py": ""}, "python3 ."),
    ({"todo/__main__.py": "", "todo/__init__.py": ""}, "python3 -m todo"),
    ({"src/todo/__main__.py": ""}, "PYTHONPATH=src python3 -m todo"),
    ({"app.py": "", ".venv/bin/python": ""}, ".venv/bin/python app.py"),
    ({"run.sh": "echo hi\n"}, "sh run.sh"),
    ({"index.html": "<p>hi</p>"}, f"{launch.opener()} index.html"),
])
def test_the_guess_from_the_files(tmp_path, files, command):
    for name, text in files.items():
        put(str(tmp_path), name, text)
    found = launch.guess(str(tmp_path))
    assert found is not None and found.command == command
    assert found.source == launch.FROM_GUESS and found.why


@pytest.mark.parametrize("files", [
    {}, {"README.md": "words"},
    {"Makefile": "build:\n\tcc x.c\nrunner := 1\n"},
    {"package.json": "{not json"},
    {"a/__main__.py": "", "b/__main__.py": ""},
])
def test_no_guess_when_nothing_looks_runnable(tmp_path, files):
    for name, text in files.items():
        put(str(tmp_path), name, text)
    assert launch.guess(str(tmp_path)) is None


def test_the_owner_beats_the_agent_beats_the_guess(ws):
    project = make(ws)
    put(project.workspace_dir, "main.py")
    assert launch.resolve(project).command == "python3 main.py"
    assert project.set_run_command("python3 main.py --demo", "TA-001")
    assert not project.set_run_command("python3 main.py --demo", "TA-002")
    assert not project.set_run_command("  ", "TA-002")
    found = launch.resolve(project)
    assert (found.command, found.source) == ("python3 main.py --demo",
                                             launch.FROM_AGENT)
    assert "TA-001" in found.why
    project.set_run_override("make demo")
    assert launch.resolve(project).source == launch.FROM_OWNER
    project.set_run_command("python3 main.py --other", "TA-003")
    assert launch.resolve(project).command == "make demo"
    assert "your own command still wins" in project.log_snapshot()[-1].text
    again = Project(project.path).load()
    assert (again.run_command, again.run_from, again.run_override) == \
        ("python3 main.py --other", "TA-003", "make demo")
    project.set_run_override("")
    assert launch.resolve(project).command == "python3 main.py --other"


# ---------------------------------------------------------------------------
# The engine keeps what the agent says
# ---------------------------------------------------------------------------

def test_a_build_that_says_how_to_run_it(ws, engine, script):
    script.add("implement", {"final": "Built it.\nDROPBUILD-RUN: python3 "
                                      "todo.py\nDROPBUILD-RESULT: DONE"})
    script.add("test", "All good.\nDROPBUILD-RESULT: PASS")
    project = make(ws)
    ticket = project.new_ticket("Add due dates")
    started(engine, project)
    drive(engine, lambda: ticket.column == model.REVIEW)
    assert (project.run_command, project.run_from) == ("python3 todo.py",
                                                       ticket.id)
    # The line is not left in the agent's comment.
    assert all("DROPBUILD-RUN" not in c["text"] for c in ticket.comments)
    assert Project(project.path).load().run_command == "python3 todo.py"


def test_a_failed_test_still_says_how_to_run_it(ws, engine, script):
    script.add("test", "DROPBUILD-RUN: make run\nDROPBUILD-RESULT: FAIL: no")
    project = make(ws)
    ticket = project.new_ticket("Add due dates")
    started(engine, project)
    drive(engine, lambda: ticket.column == model.IN_PROCESS
          and ticket.attempts == 1)
    assert project.run_command == "make run"


def test_asking_the_agent_how_to_start_it(ws, engine, script):
    project = make(ws)
    assert engine.launch(project)
    assert engine.launching(project)
    assert not engine.launch(project)
    settle(engine)
    assert not engine.launching(project)
    assert (project.run_command, project.run_from) == ("python3 main.py",
                                                       "launch")
    call = script.calls()[0]
    assert call["stage"] == "launch" and call["argv"] == ["--read-only"]
    assert os.path.exists(os.path.join(project.runs_dir, "launch",
                                       "01-launch.prompt.md"))
    assert project.tickets == {}


@pytest.mark.parametrize("answer, said", [
    ("Nothing here yet.\nDROPBUILD-RUN: NONE", "found nothing to run yet: "
                                               "Nothing here yet."),
    ("I am not sure.", "had no DROPBUILD-RUN: line"),
    ({"final": "", "exit": 3}, "Could not find how to start it"),
])
def test_the_agent_cannot_say(ws, engine, script, answer, said):
    script.add("launch", answer)
    project = make(ws)
    engine.launch(project)
    settle(engine)
    assert project.run_command == ""
    assert said in project.log_snapshot()[-1].text
