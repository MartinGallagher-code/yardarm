# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Martin J. Gallagher
"""Projects on disk: everything about a project stays in its directory."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import threading

import pytest

from yardarm import model, store
from yardarm.store import (LOG_AGENT, LOG_EVENT, InstanceLocked, Project,
                             Workspace)


def test_a_new_project_is_one_directory(ws):
    with ws.lock:
        project = ws.create_project("Todo app", git=False)
    assert project.path == os.path.join(ws.root, "todo-app")
    assert sorted(os.listdir(project.path)) == [
        "activity.log", "project.json", "requirements.md", "runs",
        "tickets", "workspace"]
    assert "# Todo app" in project.requirements
    assert not project.requirements_written()
    project.set_requirements("Real words")
    assert project.requirements == "Real words\n"
    assert project.requirements_written()
    with ws.lock:
        second = ws.create_project("Todo app", key="xy", git=False)
    assert second.slug == "todo-app-2"
    assert second.key == "XY"


def test_projects_and_tickets_read_back(ws):
    with ws.lock:
        project = ws.create_project("Todo app", git=False)
    project.agent = "claude"
    project.parallel = 3
    project.state = model.RUNNING
    project.auto_approve = True
    project.save()
    ticket = project.new_ticket("Add dates", "Words", "high")
    project.note(ticket, "A note")
    project.comment(ticket, model.AUTHOR_HUMAN, "A comment")
    project.move(ticket, model.BLOCKED, model.AUTHOR_HUMAN, "stuck")
    again = Workspace(ws.root).load()
    copy = again.projects["todo-app"]
    assert (copy.name, copy.key, copy.agent, copy.parallel, copy.state,
            copy.auto_approve) == \
        ("Todo app", "TA", "claude", 3, model.RUNNING, True)
    loaded = copy.tickets["TA-001"]
    assert loaded.to_dict() == ticket.to_dict()
    assert loaded.column == model.BLOCKED
    assert copy.counts()[model.BLOCKED] == 1
    texts = [line.text for line in copy.log_snapshot()]
    assert "Note added" in texts and "Comment added" in texts
    assert any("Backlog -> Blocked by you: stuck" in t for t in texts)


def test_ticket_numbers_are_never_reused(ws):
    with ws.lock:
        project = ws.create_project("Todo app", git=False)
    first = project.new_ticket("One")
    # A ticket file copied in by hand with a higher number.
    data = dict(first.to_dict(), id="TA-007")
    with open(project.ticket_file("TA-007"), "w") as handle:
        json.dump(data, handle)
    again = Project(project.path).load()
    assert again.new_ticket("Next").id == "TA-008"


def test_odd_files_are_survived(ws):
    with ws.lock:
        project = ws.create_project("Todo app", git=False)
    with open(project.ticket_file("broken"), "w") as handle:
        handle.write("{not json")
    with open(os.path.join(project.tickets_dir, "notes.txt"), "w") as handle:
        handle.write("hello")
    with open(project.project_file, "w") as handle:
        json.dump({"name": "Todo app", "state": "exploded",
                   "parallel": "many"}, handle)
    with open(project.log_file, "a") as handle:
        handle.write("garbage line\n")
    again = Project(project.path).load()
    assert again.tickets == {}
    assert again.state == model.PAUSED
    assert again.parallel == 0
    assert all(line.text != "garbage line" for line in again.log_snapshot())


def test_the_log_is_tab_separated_and_split(ws):
    with ws.lock:
        project = ws.create_project("Todo app", git=False)
    project.log("TA-001", LOG_AGENT, "line one\n\nline\ttwo\x07")
    lines = project.log_snapshot()[-2:]
    assert [(x.ticket, x.kind, x.text) for x in lines] == [
        ("TA-001", LOG_AGENT, "line one"),
        ("TA-001", LOG_AGENT, "line    two")]
    with open(project.log_file) as handle:
        raw = handle.read().strip().split("\n")[-1]
    assert raw.split("\t")[1:] == ["TA-001", "agent", "line    two"]
    assert project.last_activity() == lines[-1].when


def test_the_log_rotates(ws, monkeypatch):
    monkeypatch.setattr(store, "LOG_ROTATE_BYTES", 400)
    with ws.lock:
        project = ws.create_project("Todo app", git=False)
    for n in range(20):
        project.log("", LOG_EVENT, f"event number {n}")
    assert os.path.exists(project.log_file + ".1")
    assert os.path.getsize(project.log_file) <= 400


def test_logging_from_many_threads(ws):
    with ws.lock:
        project = ws.create_project("Todo app", git=False)

    def spam(n):
        for i in range(200):
            project.log(f"T-{n}", LOG_AGENT, f"{n}:{i}")

    threads = [threading.Thread(target=spam, args=(n,)) for n in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    again = Project(project.path).load()
    assert len([x for x in again.log_snapshot() if x.kind == LOG_AGENT]) \
        == 800


def test_one_yardarm_per_root(tmp_path):
    first = Workspace(str(tmp_path / "root"))
    first.acquire()
    second = Workspace(str(tmp_path / "root"))
    with pytest.raises(InstanceLocked):
        second.acquire()
    first.release()
    second.acquire()
    second.release()
    second.release()


def test_a_hidden_or_stray_directory_is_not_a_project(ws):
    os.makedirs(os.path.join(ws.root, "stray"))
    os.makedirs(os.path.join(ws.root, ".hidden"))
    assert ws.load().projects == {}


@pytest.mark.skipif(shutil.which("git") is None, reason="git not installed")
def test_git(tmp_path, monkeypatch):
    directory = str(tmp_path / "repo")
    os.makedirs(directory)
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(tmp_path / "gitconfig"))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    assert store.git_commit(directory, "x") == ""
    assert store.init_git(directory)
    assert store.init_git(directory)
    assert store.git_commit(directory, "x") == "nothing to commit"
    with open(os.path.join(directory, "a.txt"), "w") as handle:
        handle.write("a")
    assert store.git_commit(directory, "First").startswith("committed")
    log = subprocess.run(["git", "log", "--format=%an %s"], cwd=directory,
                         capture_output=True, text=True).stdout
    assert log.strip() == "yardarm First"


def test_git_missing(tmp_path, monkeypatch):
    monkeypatch.setattr(shutil, "which", lambda name: None)
    assert not store.init_git(str(tmp_path))
    assert store.git_commit(str(tmp_path), "x") == ""
