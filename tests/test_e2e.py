# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Martin J. Gallagher
"""The real program on a real terminal: start it, let it work, quit it."""

from __future__ import annotations

import fcntl
import json
import os
import pty
import select
import struct
import subprocess
import sys
import termios
import time

from yardarm import model
from yardarm.store import Workspace

from support import STUB_AGENT

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
F10 = b"\x1b[21~"


def test_yardarm_works_a_ticket_to_review_and_quits(tmp_path, script):
    root = tmp_path / "projects"
    config_dir = tmp_path / "config" / "yardarm"
    config_dir.mkdir(parents=True)
    (config_dir / "config.ini").write_text(
        f"[workspace]\nroot = {root}\ngit = no\n"
        f"[agent]\nuse = stub\n"
        f"[agent:stub]\ncommand = {sys.executable} {STUB_AGENT} {{stage}} "
        f"{{last_message}} {{mode_args}}\n"
        f"read_args = --read-only\nwrite_args = --write\n")
    ws = Workspace(str(root))
    ws.acquire()
    ws.load()
    with ws.lock:
        project = ws.create_project("Todo app", requirements="Todos.\n",
                                    git=False)
    ticket = project.new_ticket("Add due dates", "Each todo gets a date.")
    project.state = model.RUNNING
    project.save()
    ws.release()
    ticket_file = project.ticket_file(ticket.id)

    master, slave = pty.openpty()
    fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack("HHHH", 30, 110, 0, 0))
    env = dict(os.environ, XDG_CONFIG_HOME=str(tmp_path / "config"),
               TERM="xterm-256color", STUB_SCRIPT=script.path)
    proc = subprocess.Popen([sys.executable, "-m", "yardarm"],
                            stdin=slave, stdout=slave, stderr=slave, env=env,
                            cwd=REPO, start_new_session=True)
    os.close(slave)
    screen = b""

    def pump(seconds: float) -> None:
        nonlocal screen
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            ready, _, _ = select.select([master], [], [], 0.05)
            if ready:
                try:
                    screen += os.read(master, 65536)
                except OSError:
                    return

    def column() -> str:
        with open(ticket_file, encoding="utf-8") as handle:
            return json.load(handle)["column"]

    try:
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline and column() != model.REVIEW:
            pump(0.2)
        assert column() == model.REVIEW
        pump(0.6)
        assert b"Todo app" in screen
        os.write(master, F10)
        # F10 asks first; it does not quit on its own.
        for _ in range(50):
            pump(0.1)
            if b"Quit yardarm?" in screen:
                break
        assert b"Quit yardarm?" in screen
        assert proc.poll() is None
        os.write(master, b"y")
        for _ in range(100):
            pump(0.1)
            if proc.poll() is not None:
                break
        assert proc.wait(timeout=10) == 0
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()
        os.close(master)
    with open(ticket_file, encoding="utf-8") as handle:
        data = json.load(handle)
    # The design review (DB-042) is on by default, before the build; so is
    # the code review: two reviewers side by side, the room max_parallel (2)
    # leaves.
    assert [run["stage"] for run in data["runs"]] == \
        ["design", "design_review", "implement", "test", "review", "review"]
    assert any(c["text"].startswith("Design review passed")
               for c in data["comments"])
    assert data["comments"][-1]["text"].startswith(
        "Code review passed (2 reviewers)")
    # The lock was given back on the way out.
    again = Workspace(str(root))
    again.acquire()
    again.release()
