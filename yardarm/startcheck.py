# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Martin J. Gallagher
"""The start check (DB-050): does the program start the way a person
starts it?

The testers and the project's checks run in the ticket's worktree, where
the agents have set things up by hand -- a ``.venv`` with a newer Python's
packages in it, a ``node_modules``, a build -- none of which is merged.
So a ticket can pass every test and still leave a project whose run
command fails at once for the person who runs it.  Before a code ticket is
passed, yardarm therefore:

1. copies the ticket's files as they will be merged into a fresh folder:
   what git tracks, and new files it does not ignore -- no ``.venv``, no
   ``node_modules``, no build output (without git, the tree less those);
2. runs the project's run command there with ``/bin/sh -c``, in a
   pseudo-terminal (so a program with a screen of its own can draw it),
   with nothing typed, at low priority and marked as the agents' runs are;
3. passes it when the command exits with status 0, or is still running and
   has printed nothing for :data:`QUIET_SECONDS` -- a server, or a program
   waiting for a person -- and fails it on any other exit, or when it is
   still busy after the time allowed.

The standard library only.
"""

from __future__ import annotations

import fcntl
import os
import pty
import select
import shutil
import signal
import struct
import subprocess
import tempfile
import termios
import threading
import time
from dataclasses import dataclass
from typing import List, Optional

from . import procs
from .agent import strip_ansi

#: How long a program may run quietly before it counts as started.
QUIET_SECONDS = 20.0
#: What is left out of a copy made without git.
SKIP_DIRS = frozenset((".git", ".venv", "venv", "node_modules", "__pycache__",
                       ".mypy_cache", ".pytest_cache", ".ruff_cache", "dist",
                       "build", ".tox", ".yardarm"))
#: The most output kept in memory.
OUTPUT_LIMIT = 256 * 1024
#: The terminal the program is given.
ROWS, COLS = 30, 100

PASS_EXITED = "exited 0"
PASS_RUNNING = "kept running"


@dataclass
class StartResult:
    """How the start check went."""

    command: str
    ok: bool
    #: In a few words: "exited 0", "kept running", "exited 127", ...
    how: str
    exit_code: Optional[int] = None
    seconds: float = 0.0
    #: What it printed, escape codes taken out.
    output: str = ""
    cancelled: bool = False

    def tail(self, lines: int = 40) -> List[str]:
        return [line for line in self.output.split("\n")
                if line.strip()][-lines:]


def clean_copy(source: str, dest: str) -> int:
    """Copy ``source``'s files as they would be merged into ``dest``: git's
    tracked files and the untracked ones it does not ignore; without git,
    everything but :data:`SKIP_DIRS`.  How many files."""
    os.makedirs(dest, exist_ok=True)
    names: List[str] = []
    try:
        out = subprocess.run(
            ["git", "-C", source, "ls-files", "-z", "--cached", "--others",
             "--exclude-standard"], capture_output=True, timeout=60)
        if out.returncode == 0:
            names = [n for n in out.stdout.decode("utf-8", "replace")
                     .split("\0") if n]
    except (OSError, subprocess.SubprocessError):
        names = []
    if not names:
        for top, dirs, files in os.walk(source):
            dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
            for name in files:
                names.append(os.path.relpath(os.path.join(top, name), source))
    copied = 0
    for name in names:
        src = os.path.join(source, name)
        if not os.path.lexists(src) or os.path.isdir(src) \
                and not os.path.islink(src):
            continue                       # deleted, or a submodule
        target = os.path.join(dest, name)
        os.makedirs(os.path.dirname(target), exist_ok=True)
        if os.path.islink(src):
            os.symlink(os.readlink(src), target)
        else:
            shutil.copy2(src, target)
        copied += 1
    return copied


def _stop(proc: subprocess.Popen) -> None:
    for sig in (signal.SIGTERM, signal.SIGKILL):
        if proc.poll() is not None:
            return
        try:
            os.killpg(proc.pid, sig)
        except OSError:
            return
        try:
            proc.wait(3)
        except subprocess.TimeoutExpired:
            continue


def run(command: str, cwd: str, log_path: str, minutes: float = 5.0,
        quiet: float = QUIET_SECONDS, tag: str = "", nice: int = 0,
        limit: int = 0, cancel: Optional[threading.Event] = None
        ) -> StartResult:
    """Run ``command`` in ``cwd`` as a person would start it, and judge it
    (see the module's notes).  Its output goes to ``log_path`` too."""
    cancel = cancel or threading.Event()
    began = time.monotonic()
    master, slave = pty.openpty()
    try:
        fcntl.ioctl(slave, termios.TIOCSWINSZ,
                    struct.pack("HHHH", ROWS, COLS, 0, 0))
    except OSError:
        pass
    env = dict(os.environ, TERM="xterm-256color", PYTHONUNBUFFERED="1",
               COLUMNS=str(COLS), LINES=str(ROWS))
    if tag:
        env[procs.MARK] = tag
    argv = ["/bin/sh", "-c", command]
    if nice or limit:
        argv = procs.wrap(argv, nice, limit)
    os.makedirs(os.path.dirname(log_path) or ".", exist_ok=True)
    log = open(log_path, "w", encoding="utf-8")
    log.write(f"# started {time.strftime('%Y-%m-%d %H:%M:%S')}\n"
              f"# command: {command}\n# directory: {cwd}\n")
    log.flush()
    try:
        proc = subprocess.Popen(argv, cwd=cwd, stdin=slave, stdout=slave,
                                stderr=slave, env=env,
                                start_new_session=True, close_fds=True)
    except OSError as exc:
        os.close(slave)
        os.close(master)
        log.write(f"# could not start: {exc}\n")
        log.close()
        return StartResult(command, False, f"could not start: {exc}")
    os.close(slave)
    chunks: List[str] = []
    size = 0
    last = time.monotonic()
    how = ""
    ok = False
    cancelled = False

    def take(data: bytes) -> None:
        nonlocal size, last
        text = data.decode("utf-8", "replace")
        log.write(text)
        log.flush()
        if size < OUTPUT_LIMIT:
            chunks.append(text)
            size += len(text)
        last = time.monotonic()

    try:
        while True:
            try:
                ready, _, _ = select.select([master], [], [], 0.25)
            except (OSError, ValueError):
                ready = []
            if ready:
                try:
                    data = os.read(master, 65536)
                except OSError:
                    data = b""
                if data:
                    take(data)
            if proc.poll() is not None:
                # What it printed last, then its verdict.
                while True:
                    try:
                        ready, _, _ = select.select([master], [], [], 0.1)
                        data = os.read(master, 65536) if ready else b""
                    except OSError:
                        data = b""
                    if not data:
                        break
                    take(data)
                code = proc.returncode
                ok = code == 0
                how = PASS_EXITED if ok else (
                    f"exited {code}" if code is not None and code >= 0
                    else f"was killed by signal {-(code or 0)}")
                break
            now = time.monotonic()
            if cancel.is_set():
                _stop(proc)
                how, cancelled = "stopped", True
                break
            if now - last >= quiet and now - began >= quiet:
                _stop(proc)
                how, ok = PASS_RUNNING, True
                break
            if now - began >= minutes * 60:
                _stop(proc)
                how = (f"was still busy after {minutes:g} minutes, printing "
                       f"as it went")
                break
    finally:
        try:
            os.close(master)
        except OSError:
            pass
        seconds = time.monotonic() - began
        log.write(f"\n# {how} after {seconds:.1f} s\n")
        log.close()
    output = strip_ansi("".join(chunks)).replace("\r\n", "\n") \
        .replace("\r", "\n")
    return StartResult(command, ok, how, proc.returncode
                       if how not in (PASS_RUNNING, "stopped") else None,
                       seconds, output, cancelled)


def check(command: str, source: str, log_path: str, **kwargs) -> StartResult:
    """Copy ``source`` clean and run ``command`` there (see :func:`run`);
    the copy is removed afterwards."""
    scratch = tempfile.mkdtemp(prefix="yardarm-start-")
    try:
        try:
            copied = clean_copy(source, os.path.join(scratch, "project"))
        except OSError as exc:
            return StartResult(command, False, f"could not be copied: {exc}")
        result = run(command, os.path.join(scratch, "project"), log_path,
                     **kwargs)
        if copied == 0 and not result.ok:
            result.how += " (no files to copy)"
        return result
    finally:
        shutil.rmtree(scratch, ignore_errors=True)
