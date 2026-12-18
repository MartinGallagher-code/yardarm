# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Martin J. Gallagher
"""Every process an agent run starts: capped, found again, and stopped.

An agent is more than one process: codex or claude, the shells it runs
commands in, builds, installs, test runners, and sometimes a server or a
watcher it starts and never stops.  Left alone, a run can fill the machine:
something that starts copies of itself grows a tree of processes wider at
every level.  So:

* **A cap.**  Every run starts through a small wrapper (:func:`wrap`) that
  lowers its priority and sets the operating system's limit on how many
  processes it may make (``RLIMIT_NPROC``).  Past it, a fork fails with
  "resource temporarily unavailable" inside the run, and the machine is
  still yours.
* **A count.**  A run's processes are those in its session -- each run is
  started as a session of its own, and its children stay in it even when
  their parents have gone -- and, on Linux, any that carry its mark in their
  environment (``YARDARM_AGENT=<root>.<project>.<run>``), which catches the
  few that start a session of their own.  The engine counts them every
  second or so and stops everything if together they pass
  ``max_processes``.
* **Clean-up.**  When a run ends, however it ends, what is left of it is
  stopped; when yardarm quits, everything its agents started is stopped;
  and when it starts, on Linux, anything an earlier session left (it
  crashed, or was killed) is stopped too.

Only agent runs are counted.  A program you start with ``x`` or a shell you
open with ``!`` is yours and is left alone.
"""

from __future__ import annotations

import hashlib
import itertools
import os
import re
import signal
import subprocess
import sys
import threading
import time
from typing import Dict, List, NamedTuple, Optional

#: The environment variable that marks an agent run's processes.
MARK = "YARDARM_AGENT"

_counter = itertools.count(1)
_lock = threading.Lock()
#: Runs whose processes may still be about: mark -> session id.
_sessions: Dict[str, int] = {}


class Proc(NamedTuple):
    pid: int
    ppid: int
    sid: int
    mark: str            # "" where it cannot be read (macOS) or is not set
    rss: int = 0         # resident memory, bytes


# ---------------------------------------------------------------------------
# Marks
# ---------------------------------------------------------------------------

def root_tag(root: str) -> str:
    """A projects folder's part of the mark: short, with no spaces in it."""
    path = os.path.abspath(os.path.expanduser(root))
    return hashlib.sha1(path.encode("utf-8")).hexdigest()[:12]


def project_tag(root: str, slug: str) -> str:
    return f"{root_tag(root)}.{re.sub(r'[^A-Za-z0-9_-]', '_', slug)}"


def run_tag(root: str, slug: str) -> str:
    """A new run's whole mark."""
    return f"{project_tag(root, slug)}.{os.getpid()}-{next(_counter)}"


def _matches(value: str, prefix: str) -> bool:
    return bool(value) and (value == prefix or value.startswith(prefix + "."))


def register(tag: str, sid: int) -> None:
    """A run has started as session ``sid`` (its agent's pid)."""
    if tag:
        with _lock:
            _sessions[tag] = sid


# ---------------------------------------------------------------------------
# The process table
# ---------------------------------------------------------------------------

_PAGE = os.sysconf("SC_PAGE_SIZE") if hasattr(os, "sysconf") else 4096


def _linux_table() -> List[Proc]:
    uid = os.getuid()
    key = (MARK + "=").encode()
    out: List[Proc] = []
    for name in os.listdir("/proc"):
        if not name.isdigit():
            continue
        base = f"/proc/{name}"
        try:
            if os.stat(base).st_uid != uid:
                continue
            with open(base + "/stat", "rb") as handle:
                stat = handle.read().decode("utf-8", "replace")
            # The command may hold spaces and brackets: split after the last ")".
            fields = stat[stat.rindex(")") + 2:].split()
            if fields[0] in ("Z", "X"):      # finished, waiting to be reaped
                continue
            ppid, sid = int(fields[1]), int(fields[3])
            rss = int(fields[21]) * _PAGE
        except (OSError, ValueError, IndexError):
            continue
        mark = ""
        try:
            with open(base + "/environ", "rb") as handle:
                for item in handle.read().split(b"\0"):
                    if item.startswith(key):
                        mark = item[len(key):].decode("utf-8", "replace")
                        break
        except OSError:
            pass
        out.append(Proc(int(name), ppid, sid, mark, rss))
    return out


def _ps_table() -> List[Proc]:
    """The same from ``ps`` and ``getsid`` (macOS and the BSDs: no /proc,
    and no reading another process's environment)."""
    out = subprocess.run(["ps", "-A", "-o", "pid=,ppid=,uid=,rss=,stat="],
                         capture_output=True, text=True, timeout=10,
                         errors="replace").stdout
    uid = os.getuid()
    table: List[Proc] = []
    for line in out.splitlines():
        parts = line.split()
        if len(parts) != 5 or not all(p.isdigit() for p in parts[:4]):
            continue
        if parts[4].startswith("Z"):         # finished, waiting to be reaped
            continue
        if int(parts[2]) != uid:
            continue
        pid = int(parts[0])
        try:
            sid = os.getsid(pid)
        except OSError:
            continue
        table.append(Proc(pid, int(parts[1]), sid, "", int(parts[3]) * 1024))
    return table


def table() -> List[Proc]:
    """This user's processes, with their sessions and marks.  Never raises:
    a count must not be what breaks yardarm."""
    try:
        found = _linux_table() if os.path.isdir("/proc/self") \
            else _ps_table()
    except Exception:
        return []
    me = os.getpid()
    return [p for p in found if p.pid != me]


def _owner(proc: Proc, sessions: Dict[int, str]) -> str:
    """The mark of the run a process belongs to, or ""."""
    return proc.mark or sessions.get(proc.sid, "")


def owned(prefix: str, rows: Optional[List[Proc]] = None) -> List[Proc]:
    """The processes of every run whose mark is ``prefix`` or under it."""
    with _lock:
        sessions = {sid: tag for tag, sid in _sessions.items()}
    rows = table() if rows is None else rows
    return [p for p in rows if _matches(_owner(p, sessions), prefix)]


def find(prefix: str) -> List[int]:
    return sorted(p.pid for p in owned(prefix))


class Usage(NamedTuple):
    """What one project's agents are using."""

    processes: int
    memory: int          # bytes


def usage_by_project(root: str) -> Dict[str, Usage]:
    """How many processes, and how much memory, each project's agents have:
    slug -> Usage."""
    head = root_tag(root) + "."
    with _lock:
        sessions = {sid: tag for tag, sid in _sessions.items()}
    counts: Dict[str, int] = {}
    memory: Dict[str, int] = {}
    for proc in table():
        mark = _owner(proc, sessions)
        if mark.startswith(head):
            slug = mark[len(head):].split(".", 1)[0]
            counts[slug] = counts.get(slug, 0) + 1
            memory[slug] = memory.get(slug, 0) + proc.rss
    return {slug: Usage(n, memory[slug]) for slug, n in counts.items()}


def count_by_project(root: str) -> Dict[str, int]:
    """How many processes each project's agents have: slug -> n."""
    return {slug: use.processes
            for slug, use in usage_by_project(root).items()}


def total_memory() -> int:
    """The machine's memory, in bytes (0 when it cannot be told)."""
    try:
        return int(os.sysconf("SC_PHYS_PAGES")) * int(_PAGE)
    except (AttributeError, ValueError, OSError):
        return 0


def human_bytes(n: int) -> str:
    """Memory in a few characters: 640M, 2.1G."""
    if n >= 1 << 30:
        return f"{n / (1 << 30):.1f}G"
    return f"{max(0, n) >> 20}M"


def user_tasks() -> int:
    """How many processes this user has -- threads too on Linux, where the
    process limit counts them."""
    if os.path.isdir("/proc/self"):
        uid = os.getuid()
        total = 0
        for name in os.listdir("/proc"):
            if not name.isdigit():
                continue
            try:
                if os.stat(f"/proc/{name}").st_uid != uid:
                    continue
                total += len(os.listdir(f"/proc/{name}/task"))
            except OSError:
                continue
        return total
    return len(table()) + 1


# ---------------------------------------------------------------------------
# Stopping
# ---------------------------------------------------------------------------

def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    try:                                     # a zombie child is not alive
        done, _ = os.waitpid(pid, os.WNOHANG)
        return done == 0
    except ChildProcessError:
        return True


def _send(pids, sig: int) -> None:
    for pid in pids:
        try:
            os.kill(pid, sig)
        except (ProcessLookupError, PermissionError):
            pass


def _linux_snapshot(pids: List[int]) -> str:
    rows = []
    for pid in pids:
        base = f"/proc/{pid}"
        try:
            with open(base + "/stat", "rb") as handle:
                stat = handle.read().decode("utf-8", "replace")
            fields = stat[stat.rindex(")") + 2:].split()
            with open(base + "/cmdline", "rb") as handle:
                command = handle.read().replace(b"\0", b" ").decode(
                    "utf-8", "replace").strip()
        except (OSError, ValueError, IndexError):
            continue
        command = command or stat[stat.index("(") + 1:stat.rindex(")")]
        rss = int(fields[21]) * _PAGE // 1024
        rows.append(f"{pid:>7} {int(fields[1]):>7} {rss:>9} {command}")
    return "\n".join(rows) + ("\n" if rows else "")


def snapshot(pids: List[int]) -> str:
    """These processes -- pid, parent, memory in KB, command -- as text."""
    if not pids:
        return ""
    if os.path.isdir("/proc/self"):
        return _linux_snapshot(pids)
    try:
        return subprocess.run(
            ["ps", "-o", "pid=,ppid=,rss=,command=", "-p",
             ",".join(str(p) for p in pids[:2000])],
            capture_output=True, text=True, timeout=20,
            errors="replace").stdout
    except Exception:
        return ""


def stop(prefix: str, grace: float = 2.0, freeze: bool = False,
         record: Optional[str] = None) -> int:
    """Stop every process of the runs marked ``prefix``; how many there were.

    Normally they are asked to end (SIGTERM), and made to after ``grace``.
    With ``freeze`` -- too many processes -- every one is first stopped
    where it stands (SIGSTOP), over and over until no new one appears, so
    nothing can start another while they are killed; ``record`` names a file
    to write what they were to first.
    """
    seen: Dict[int, None] = {}
    if freeze:
        for _ in range(8):
            fresh = [pid for pid in find(prefix) if pid not in seen]
            if not fresh:
                break
            _send(fresh, signal.SIGSTOP)
            seen.update(dict.fromkeys(fresh))
        if record:
            text = snapshot(sorted(seen))
            try:
                with open(record, "w", encoding="utf-8") as handle:
                    handle.write("PID PARENT RSS(KB) COMMAND\n" + text)
            except OSError:
                pass
        _send(seen, signal.SIGKILL)
    else:
        seen.update(dict.fromkeys(find(prefix)))
        _send(seen, signal.SIGTERM)
        deadline = time.monotonic() + grace
        left = [pid for pid in seen if _alive(pid)]
        while left and time.monotonic() < deadline:
            time.sleep(0.05)
            left = [pid for pid in left if _alive(pid)]
        _send(left, signal.SIGKILL)
    # Anything that started while the others were stopping gets the same.
    for _ in range(3):
        late = [pid for pid in find(prefix) if pid not in seen]
        if not late:
            break
        _send(late, signal.SIGKILL)
        seen.update(dict.fromkeys(late))
    # A killed process takes a moment to be gone; return once they are.
    deadline = time.monotonic() + 1.0
    while time.monotonic() < deadline and any(_alive(pid) for pid in seen):
        time.sleep(0.02)
    _forget_finished()
    return len(seen)


def _forget_finished() -> None:
    """Drop the sessions that have nothing left in them -- only those known
    before the processes were looked at: one registered while they were is
    not in the table yet, and is not finished."""
    with _lock:
        known = dict(_sessions)
    live = {p.sid for p in table()}
    with _lock:
        for tag, sid in known.items():
            if sid not in live and _sessions.get(tag) == sid:
                del _sessions[tag]


# ---------------------------------------------------------------------------
# The cap
# ---------------------------------------------------------------------------

#: Run as ``python -c WRAPPER NICE LIMIT ARGV...``: lowers its priority, caps
#: how many processes its user may have from here on, and becomes the agent.
WRAPPER = """\
import os, resource, sys
nice, limit, argv = int(sys.argv[1]), int(sys.argv[2]), sys.argv[3:]
if nice:
    try:
        os.nice(nice)
    except OSError:
        pass
if limit:
    try:
        soft, hard = resource.getrlimit(resource.RLIMIT_NPROC)
        if hard != resource.RLIM_INFINITY:
            limit = min(limit, hard)
        if soft == resource.RLIM_INFINITY or limit < soft:
            resource.setrlimit(resource.RLIMIT_NPROC, (limit, hard))
    except (AttributeError, ValueError, OSError):
        pass
try:
    os.execvp(argv[0], argv)
except OSError as exc:
    sys.stderr.write("yardarm: could not start %s: %s\\n" % (argv[0], exc))
    sys.exit(127)
"""


def headroom(max_processes: int) -> int:
    """How many more processes (threads, on Linux) a run may add to what its
    user already has: room for real work -- an agent and its tools are many
    threads -- but nowhere near enough to fill the machine."""
    return max(1000, 5 * max_processes)


def wrap(argv: List[str], nice: int = 0, limit: int = 0) -> List[str]:
    """``argv`` started through the wrapper, when there is anything for it
    to do."""
    if not nice and not limit:
        return list(argv)
    return [sys.executable, "-c", WRAPPER, str(nice), str(limit)] + list(argv)
