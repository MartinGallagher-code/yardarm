# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Martin J. Gallagher
"""Nothing an agent starts is left running: every run's processes carry a
mark, and whatever carries it is stopped when the run, or yardarm, ends."""

from __future__ import annotations

import os
import subprocess
import sys
import time

import pytest

from yardarm import procs
from yardarm.agent import AgentRun
from yardarm.app import App
from yardarm.engine import Engine

from support import STUB_AGENT, ScriptedDialogs, StubScreen, wait_for
from test_engine import make, settle, started


def spawn_marked(mark: str, command: str = "") -> subprocess.Popen:
    """A process of a run marked ``mark``: in a session of its own, as a
    run's agent is, and carrying the mark, as all a run's processes do.
    With no ``command``, a plain ``sleep``, started directly: Popen returns
    once it is running, so it is never caught half-way out of a shell."""
    env = dict(os.environ, **{procs.MARK: mark})
    argv = ["sh", "-c", command] if command else ["sleep", "60"]
    proc = subprocess.Popen(argv, env=env, start_new_session=True)
    procs.register(mark, proc.pid)
    return proc


LINUX = os.path.isdir("/proc/self")


def memory_of(root: str) -> int:
    """What a root's agents use -- nothing for the moment a process is
    between its shell and the program it becomes."""
    return sum(use.memory for use in procs.usage_by_project(root).values())


def alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    try:
        done, _ = os.waitpid(pid, os.WNOHANG)
        return done == 0
    except ChildProcessError:
        return True


@pytest.fixture
def leftovers():
    """Processes a test starts; any still running at the end are killed."""
    started_: list = []
    yield started_
    for proc in started_:
        if proc.poll() is None:
            proc.kill()
            proc.wait()


# ---------------------------------------------------------------------------
# Marks
# ---------------------------------------------------------------------------

def test_marks_name_the_root_the_project_and_the_run(tmp_path):
    root = str(tmp_path)
    tag = procs.run_tag(root, "todo app")
    assert tag.startswith(procs.project_tag(root, "todo app") + ".")
    assert procs.project_tag(root, "todo app").startswith(
        procs.root_tag(root) + ".")
    assert " " not in tag
    assert procs.run_tag(root, "x") != procs.run_tag(root, "x")
    assert procs.root_tag(root) != procs.root_tag(str(tmp_path / "other"))


def test_finding_and_stopping_marked_processes(tmp_path, leftovers):
    root = str(tmp_path)
    mine = procs.project_tag(root, "todo")         # two runs of one project
    a = spawn_marked(procs.run_tag(root, "todo"))
    b = spawn_marked(procs.run_tag(root, "billing"))
    stubborn = spawn_marked(procs.run_tag(root, "todo"),
                            "trap '' TERM; while :; do sleep 1; done")
    leftovers.extend([a, b, stubborn])
    wait_for(lambda: len(procs.find(procs.root_tag(root))) >= 3,
             what="the marked processes to be seen")
    found = procs.find(mine)
    assert a.pid in found and stubborn.pid in found and b.pid not in found
    counts = procs.count_by_project(root)
    assert counts["todo"] >= 2 and counts["billing"] == 1
    assert procs.stop(mine, grace=0.5) >= 2
    wait_for(lambda: not alive(a.pid) and not alive(stubborn.pid),
             what="the run's processes to stop")
    assert alive(b.pid)                       # another project's: untouched
    wait_for(lambda: procs.find(mine) == [], timeout=5,
             what="the last of the run's processes to go")
    procs.stop(procs.root_tag(root))
    wait_for(lambda: not alive(b.pid), what="the last one")
    assert procs.stop(procs.root_tag(root)) == 0


def test_a_broken_process_table_finds_nothing(monkeypatch):
    def broken(*args, **kwargs):
        raise TypeError("not today")
    monkeypatch.setattr(procs, "_linux_table", broken)
    monkeypatch.setattr(procs, "_ps_table", broken)
    assert procs.table() == [] and procs.find("x") == []


# ---------------------------------------------------------------------------
# One run
# ---------------------------------------------------------------------------

def stub_run(tmp_path, script, answer, tag, **kwargs) -> AgentRun:
    script.add("implement", answer)
    return AgentRun([sys.executable, STUB_AGENT, "implement",
                     str(tmp_path / "final.md")], str(tmp_path / "work"),
                    "prompt", str(tmp_path / "run.log"), tag=tag, **kwargs)


def test_a_run_stops_what_it_left_running(tmp_path, script):
    tag = procs.run_tag(str(tmp_path), "todo")
    run = stub_run(tmp_path, script, {
        "final": "DONE", "spawn": ["sleep 60", "sleep 61"]}, tag)
    result = run.run()
    assert result.exit_code == 0
    wait_for(lambda: procs.find(tag) == [], timeout=10,
             what="the detached leftovers to be stopped")
    assert script.calls()[0]["mark"] == tag


def test_a_run_does_not_wait_on_output_held_open(tmp_path, script):
    tag = procs.run_tag(str(tmp_path), "todo")
    run = stub_run(tmp_path, script, {"final": "DONE",
                                      "hold": ["sleep 60"]}, tag)
    began = time.monotonic()
    result = run.run()
    assert time.monotonic() - began < 20       # not the 60 s sleep
    assert result.exit_code == 0
    assert procs.find(tag) == []


def test_a_run_goes_at_low_priority(tmp_path, script):
    run = stub_run(tmp_path, script, "DONE", "", nice=7)
    run.run()
    assert script.calls()[0]["nice"] >= min(19, os.nice(0) + 7)


def test_a_cancelled_run_takes_its_leftovers_with_it(tmp_path, script):
    tag = procs.run_tag(str(tmp_path), "todo")
    run = stub_run(tmp_path, script, {"final": "x", "spawn": ["sleep 60"],
                                      "sleep": 30}, tag)
    import threading
    done: list = []
    thread = threading.Thread(target=lambda: done.append(run.run()))
    thread.start()
    wait_for(lambda: procs.find(tag), what="the run to start its leftover")
    run.cancel()
    thread.join(20)
    assert done and done[0].cancelled
    wait_for(lambda: procs.find(tag) == [], timeout=10,
             what="the leftover to go with the run")


# ---------------------------------------------------------------------------
# The engine and the screen
# ---------------------------------------------------------------------------

def test_engine_runs_are_marked_and_low_priority(ws, engine, script,
                                                 settings):
    settings.nice = 5
    project = make(ws)
    project.new_ticket("Add due dates")
    started(engine, project)
    engine.tick()
    settle(engine)
    call = script.calls()[0]
    assert call["mark"].startswith(procs.project_tag(ws.root, project.slug))
    assert call["nice"] >= min(19, os.nice(0) + 5)


def test_quitting_stops_everything_the_agents_started(ws, settings, script,
                                                      leftovers):
    eng = Engine(ws, settings)
    project = make(ws)
    leftovers.append(spawn_marked(procs.run_tag(ws.root, project.slug)))
    wait_for(lambda: procs.find(procs.root_tag(ws.root)), what="the mark")
    eng.shutdown(grace=1)
    wait_for(lambda: procs.find(procs.root_tag(ws.root)) == [],
             what="the leftover to be stopped on quitting")


@pytest.mark.skipif(not LINUX, reason="only Linux lets a process read "
                    "another's environment, where the mark is")
def test_starting_stops_what_an_earlier_session_left(ws, settings, script,
                                                     leftovers, monkeypatch):
    project = make(ws)
    leftovers.append(spawn_marked(procs.run_tag(ws.root, project.slug)))
    leftovers.append(spawn_marked(procs.run_tag(ws.root, project.slug)))
    monkeypatch.setattr(procs, "_sessions", {})   # a new yardarm knows none
    wait_for(lambda: len(procs.find(procs.root_tag(ws.root))) == 2,
             what="the marks")
    eng = Engine(ws, settings)
    eng.recover()
    assert procs.find(procs.root_tag(ws.root)) == []
    assert "Stopped 2 processes an earlier session's agents left" in \
        project.log_snapshot()[-1].text
    eng.shutdown(grace=1)


def test_too_many_processes_stops_everything(ws, engine, script, settings,
                                             leftovers):
    settings.max_processes = 2
    project = make(ws)
    other = make(ws, "Other")
    started(engine, project)
    started(engine, other)
    for _ in range(3):
        leftovers.append(spawn_marked(procs.run_tag(ws.root, project.slug)))
    wait_for(lambda: len(procs.find(procs.root_tag(ws.root))) == 3,
             what="the marks")
    engine.check_processes(force=True)
    assert project.state == other.state == "paused"
    assert engine.status().startswith("STOPPED")
    assert any("over the limit of 2" in line.text
               for line in project.log_snapshot())
    wait_for(lambda: procs.find(procs.root_tag(ws.root)) == [],
             what="the processes to be stopped")
    engine.start_project(project)
    assert not engine.status().startswith("STOPPED")


def test_the_status_line_counts_the_agents_processes(ws, engine, script,
                                                     leftovers):
    project = make(ws)
    leftovers.append(spawn_marked(procs.run_tag(ws.root, project.slug)))
    wait_for(lambda: memory_of(ws.root) > 0, what="its memory to show")
    engine.check_processes(force=True)
    assert engine.process_counts == {project.slug: 1}
    assert " 1 proc " in engine.status()
    assert engine.process_memory > 0
    engine.check_processes()                  # too soon: not counted again
    assert engine.process_total() == 1


def test_k_stops_every_agent(ws, engine, script, settings, monkeypatch,
                             leftovers):
    app = App(StubScreen(), ws, engine, settings)
    project = make(ws)
    script.add("design", {"final": "x", "sleep": 30})
    project.new_ticket("Add due dates")
    started(engine, project)
    engine.tick()
    leftovers.append(spawn_marked(procs.run_tag(ws.root, project.slug)))
    ScriptedDialogs(monkeypatch, confirm=[False])
    app.handle_key(ord("K"))
    assert project.state == "running"
    ScriptedDialogs(monkeypatch, confirm=[True])
    app.handle_key(ord("K"))
    assert project.state == "paused"
    assert "Stopped 1 run and" in app.message
    settle(engine)
    wait_for(lambda: procs.find(procs.root_tag(ws.root)) == [],
             what="everything to be stopped")


def test_too_much_memory_stops_everything(ws, engine, script, settings,
                                          leftovers, monkeypatch):
    settings.max_memory = 10
    project = make(ws)
    started(engine, project)
    leftovers.append(spawn_marked(procs.run_tag(ws.root, project.slug)))
    wait_for(lambda: memory_of(ws.root) > 0, what="its memory to show")
    # A machine with so little memory that one sleep is over a tenth of it.
    monkeypatch.setattr(procs, "total_memory", lambda: 1024)
    engine.check_processes(force=True)
    assert project.state == "paused"
    log = [line.text for line in project.log_snapshot()]
    assert any("of memory, over 10% of the machine's" in t for t in log)
    snapshot = [t for t in log if t.startswith("What the processes were: ")]
    assert snapshot
    path = snapshot[-1].split(": ", 1)[1]
    text = open(path, encoding="utf-8").read()
    assert text.startswith("PID PARENT RSS(KB) COMMAND") and "sleep" in text
    wait_for(lambda: procs.find(procs.root_tag(ws.root)) == [],
             what="the processes to be stopped")


def test_freezing_beats_a_process_that_keeps_starting_more(tmp_path,
                                                           leftovers):
    mark = procs.run_tag(str(tmp_path), "bomb")
    # Starts a new sleeper every few milliseconds, for ever.
    leftovers.append(spawn_marked(
        mark, "while :; do sleep 30 & sleep 0.01; done"))
    # One more than the 10 asserted below: the count can include the
    # foreground "sleep 0.01", gone by the time of the freeze, so only
    # more than 11 promises the shell and at least ten sleepers.
    wait_for(lambda: len(procs.find(mark)) > 11, what="it to multiply")
    record = str(tmp_path / "snap.txt")
    assert procs.stop(mark, freeze=True, record=record) > 10
    time.sleep(0.3)
    assert procs.find(mark) == []
    assert "sleep" in open(record).read()


def test_the_wrapper_caps_and_lowers_and_execs(tmp_path):
    out = tmp_path / "out.txt"
    script = ("import os, resource, sys; open(sys.argv[1], 'w').write("
              "'%d %d' % (os.nice(0), resource.getrlimit("
              "resource.RLIMIT_NPROC)[0]))")
    # Counted once: threads other tests leave can end before a second count.
    cap = procs.user_tasks() + 500
    argv = procs.wrap([sys.executable, "-c", script, str(out)], nice=3,
                      limit=cap)
    assert subprocess.run(argv).returncode == 0
    nice, limit = map(int, out.read_text().split())
    assert nice >= min(19, os.nice(0) + 3)
    assert 0 < limit <= cap
    assert procs.wrap(["true"]) == ["true"]
    missing = subprocess.run(procs.wrap(["yardarm-no-such-agent"], nice=1),
                             capture_output=True, text=True)
    assert missing.returncode == 127 and "could not start" in missing.stderr
