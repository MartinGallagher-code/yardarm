# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Martin J. Gallagher
"""The engine: works off every running project's board in the background.

While yardarm runs, a scheduler thread looks at each project that is
*running* and starts agent runs on the tickets that need one, up to the
parallel limits -- ``max_parallel`` across everything, and each project's own
limit.  Every run gets a thread of its own; the screen never waits for one,
and a dialog left open holds up nothing but the drawing.

What a ticket needs depends on where it is:

* **No complete design yet** (any work column) -> a *design* run, until every
  field of its design document clears its bar.  A design that falls short is
  sent back with the list of what is missing, up to ``design_attempts``
  times, then the ticket is Blocked.
* **Backlog**, designed -> moved to In Process and *implemented*.
* **In Process** -> *implemented*.  DONE moves it to Testing; BLOCKED moves
  it to Blocked; a failed run -- an answer with no result line among them --
  is retried after a pause.
* **Testing** -> *tested*, by one run or, with ``fan_out``, several side by
  side, each checking its share of the acceptance criteria.  PASS (from
  every tester) runs the project's own checks, if it has a check command;
  then it moves to Review (and commits the code).  FAIL, or failing checks,
  sends it back to In Process with the failure as a comment.

With git on, a ticket is built and tested in a worktree of its own, on its
own branch (see :mod:`yardarm.branches`); PASS commits that branch, and a
person moving the ticket to Done merges it into the workspace.  If the
workspace has moved on since the ticket was tested, the branch is brought up
to date and the ticket is tested again first, and merged and put in Done the
moment it passes (``land_on_pass``): two tickets that each pass alone are
never merged untested together.  A conflict sends the ticket back to In
Process to sort it out.  At start-up, what a crash left behind -- stale
worktrees, merged branches, git lock files, a half-done merge -- is tidied.

A *docs* ticket (:mod:`yardarm.manual`) skips the design: it is written
and then reviewed, and the manual's own check must pass before it can go to
Review.  When a project has a manual, every code ticket merged into it
leaves a docs ticket behind it to bring the manual up to date.
A build or test answer that says how the project is started (a
``YARDARM-RUN:`` line) is kept on the project, whatever the verdict, and
the owner can ask for a *launch* run that answers only that.  The first one
that says how its checks are run (``YARDARM-CHECK:``) is kept the same way,
unless the owner has set a check command.

A ticket that fails ``max_attempts`` times goes to Blocked with a comment
saying why -- except one that failed testing: that goes back to be fixed,
with the failures in front of the agent, up to ``fix_rounds`` times, and
stays in Blocked with them recorded only after that (DB-033).  Moving a
ticket to Done is a person's call, from Review --
unless the project approves its own tickets (*auto-approve*): then the
tester's PASS is the approval, and each ticket in Review is landed the way
a person's Done lands it (:meth:`Engine._auto_approve`).

Testing goes before building, and building before new work, so what is
furthest along finishes first.  All of the board's state is changed under
the workspace's lock, by the engine and the screen alike.
"""

from __future__ import annotations

import os
import random
import re
import sys
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

from . import (branches, guard, launch, manual, manualsizes, model, models,
               procs, prompts, runcheck, shipslog, startcheck, trials)
from .agent import AgentRun, RunResult, out_of_tokens, token_wait
from .config import MAX_FAN_OUT, Settings
from .model import Ticket
from .store import (LOG_AGENT, LOG_ERROR, LOG_EVENT, LOG_OK, Project,
                    Workspace, git_commit)
from .theme import glyph
from .util import plural, tokens

#: How often the scheduler looks for work when nothing wakes it sooner.
TICK_SECONDS = 2.0
#: How long the engine waits before trying an agent that could not start.
MISSING_BACKOFF = 60.0
#: How long an agent that ran out of tokens is left before it is tried
#: again, by how many times in a row it has (DB-046): the last repeats for
#: as long as it takes.  A message that says when the tokens are back is
#: taken at its word instead, plus a minute.
TOKEN_WAITS = (120.0, 300.0, 600.0, 900.0, 1800.0)
#: The longest a message's own "try again in" is waited for before trying
#: anyway.
TOKEN_WAIT_MOST = 6 * 3600.0
#: How many of the last lines of failing checks go into the comment.
CHECK_TAIL = 40

#: The test, lint and type-check tools yardarm installs into a project's own
#: .venv when its checks fail for want of one (DB-045), by the name a missing
#: command or module goes by, to the package that installs it.  Only these:
#: a name an error message gives is never installed unless it is one of them.
CHECK_TOOLS = {
    "pytest": "pytest", "py.test": "pytest", "ruff": "ruff", "mypy": "mypy",
    "black": "black", "flake8": "flake8", "isort": "isort",
    "pylint": "pylint", "pyright": "pyright", "coverage": "coverage",
    "pyflakes": "pyflakes", "pycodestyle": "pycodestyle",
    "bandit": "bandit",
}
_NO_MODULE = re.compile(r"No module named ['\"]?([A-Za-z_][\w.]*)")
_NO_COMMAND = re.compile(
    r"(?:^|[\s/:'\"])([A-Za-z_][\w.-]*)['\"]?:? (?:command )?not found"
    r"|(?:^|[\s/:'\"])\.venv/bin/([A-Za-z_][\w.-]*)['\"]?: "
    r"No such file or directory", re.M)


#: The Python a project's .venv is made with, when its checks name one it
#: does not have: the one yardarm runs on unless set.
VENV_PYTHON = ""


def missing_tools(output: str, command: str = "") -> List[str]:
    """The check tools a failed check's output says are missing, as the
    packages that install them, in the order it names them.  When the
    missing command is the .venv's own Python, the tools are those the
    check command runs with it (``-m pytest``)."""
    names: List[str] = []
    for match in _NO_MODULE.finditer(output):
        names.append(match.group(1).split(".")[0])
    for match in _NO_COMMAND.finditer(output):
        name = match.group(1) or match.group(2)
        if re.fullmatch(r"python[\d.]*", name):
            names += re.findall(r"\s-m\s+([\w.]+)", command)
        else:
            names.append(name)
    packages = [CHECK_TOOLS[n] for n in names if n in CHECK_TOOLS]
    return list(dict.fromkeys(packages))
#: How long quitting waits for stopped runs to end.
SHUTDOWN_GRACE = 8.0
#: How often the agents' processes are counted against max_processes while
#: anything runs, and when nothing does.
PROCESS_CHECK_SECONDS = 1.0
PROCESS_IDLE_SECONDS = 10.0
#: The key a project's planning run is filed under.
PLAN_KEY = "#plan"
#: The key a project's questions run, before planning, is filed under.
QUESTIONS_KEY = "#" + model.STAGE_QUESTIONS
#: The key a project's motif-suggesting run is filed under.
MOTIF_KEY = "#motif"
#: The key a project's how-to-start-it run is filed under.
LAUNCH_KEY = "#launch"
#: The key a project's reading of its failures is filed under.
SHIPSLOG_KEY = "#" + model.STAGE_SHIPSLOG
#: The most of what came with a failure that is kept on the ticket.
FAILURE_KEPT = 4000
#: A whole manual's steps run with the agent chosen for building, and the
#: judge of sea trials with the one for code review.
WRITES_AS_BUILD = {model.STAGE_OUTLINE: model.STAGE_IMPLEMENT,
                   model.STAGE_CHAPTER: model.STAGE_IMPLEMENT,
                   model.STAGE_EDIT: model.STAGE_IMPLEMENT,
                   model.STAGE_JUDGE: model.STAGE_REVIEW}
#: The stages that work on a ticket's files, in its worktree.
WRITING_STAGES = (model.STAGE_IMPLEMENT, model.STAGE_TEST,
                  model.STAGE_CHAPTER, model.STAGE_EDIT)
#: The title of the docs ticket that writes the manual.
FIRST_EDITION_TITLE = "Manual: write the first edition"
#: The title of the docs ticket that collects merged work for the manual.
FOLLOW_UP_TITLE = "Manual: bring it up to date with merged work"


def _describe_motif(motif: manual.Motif) -> str:
    return (f"{motif.name}: {motif.description}\n"
            f"Colours: field {motif.field}, accent {motif.accent}, ink "
            f"{motif.ink}, paper {motif.paper}. Ornament: {motif.ornament}. "
            f"Type: headings {motif.heading_font}; body {motif.body_font}; "
            f"code {motif.code_font}.")


#: How the move to Blocked after failing testing too often is worded; the
#: fix rounds look for it (DB-033).
FAILED_TESTING = "failed testing"
#: How much of the latest failure a fix round quotes.
FAILURE_CHARS = 6000


def _last_failures(ticket: Ticket) -> str:
    """The latest failure the ticket's comments record, as a fix round
    quotes it."""
    for entry in reversed(ticket.comments):
        text = str(entry.get("text", ""))
        if entry.get("stage") in (model.STAGE_TEST, model.STAGE_REVIEW) \
                or "failed" in text.split("\n", 1)[0].lower():
            if len(text) > FAILURE_CHARS:
                text = text[:FAILURE_CHARS] + "\n[...]"
            return text
    return "(no failure was recorded; see the ticket's runs)"


def backoff(attempts: int) -> float:
    """Seconds to wait before retrying after the ``attempts``-th failure."""
    return float(min(600, 30 * 2 ** max(0, attempts - 1)))


def _thread(work: Callable[[], None]) -> None:
    threading.Thread(target=work, name="yardarm-run", daemon=True).start()


def share_out(count: int, parts: int) -> List[List[int]]:
    """``count`` things numbered from 1 shared among ``parts`` runs, each a
    run of neighbours, the shares as even as they can be."""
    out: List[List[int]] = []
    start = 1
    for index in range(parts):
        size = count // parts + (1 if index < count % parts else 0)
        out.append(list(range(start, start + size)))
        start += size
    return out


@dataclass
class Part:
    """One of a fanned-out stage's runs, going beside the others."""

    number: int
    run: AgentRun
    share: prompts.Share
    result: Optional[RunResult] = None
    #: The stage it is part of: test, or review.
    stage: str = model.STAGE_TEST

    @property
    def who(self) -> str:
        part, parts, numbers = self.share
        if self.stage == model.STAGE_CHAPTER:
            return f"Writer {part} of {parts} (chapter {numbers[0]})"
        if self.stage == model.STAGE_REVIEW:
            return (f"Reviewer {part} of {parts} "
                    f"({prompts.focus_names(numbers)})")
        return f"Tester {part} of {parts} ({prompts.criteria_label(numbers)})"


@dataclass
class CheckRun:
    """One run of the project's own checks, after the testers passed."""

    command: str
    result: RunResult
    seconds: float
    #: Its output, relative to the project's folder.
    log: str = ""
    #: What yardarm did about tools the checks found missing (DB-045):
    #: installed them into .venv and ran the checks again, or why it could
    #: not.
    note: str = ""

    @property
    def ok(self) -> bool:
        return self.result.ok

    def ended(self) -> str:
        """How it ended, for a comment: ``exited 1 after 4s``."""
        took = _seconds(self.seconds)
        if self.result.missing:
            return f"could not be started ({self.result.error})"
        if self.result.timed_out:
            return f"took too long and was stopped after {took}"
        if self.result.cancelled:
            return f"was stopped after {took}"
        return f"exited {self.result.exit_code} after {took}"


def _where(finding: Dict[str, Any]) -> str:
    """``app.py:12: `` for a finding, or nothing when it names no file."""
    if not finding.get("file"):
        return ""
    line = finding.get("line")
    return f"{finding['file']}:{line}: " if line else f"{finding['file']}: "


def _finding_line(finding: Dict[str, Any]) -> str:
    return prompts.finding_line(finding)


def _previous_findings(ticket: Ticket, share: Optional[prompts.Share]
                       ) -> List[Dict[str, Any]]:
    """The blocking findings of the code review that sent the ticket back,
    that this reviewer is to check: those of its focuses, and to the first
    reviewer any of no focus (DB-042)."""
    blocking = [f for f in ticket.findings if f.get("blocking")]
    if share is None:
        return blocking
    mine = [prompts.REVIEW_FOCUSES[n - 1][0] for n in share[2]
            if 0 < n <= len(prompts.REVIEW_FOCUSES)]
    return [f for f in blocking
            if any(name in str(f.get("focus") or "") for name in mine)
            or (not f.get("focus") and share[0] == 1)]


def _seconds(value: float) -> str:
    value = max(0, int(round(value)))
    if value < 120:
        return f"{value}s"
    return f"{value // 60}m {value % 60:02d}s"


@dataclass
class Task:
    """One ticket's stage in flight: one agent run, or for a fanned-out
    stage several side by side (``parts``)."""

    project: Project
    ticket_id: str
    stage: str
    number: int
    agent: str
    run: Optional[AgentRun] = None
    started: float = field(default_factory=time.time)
    #: Set when the run's result must be thrown away: a person moved the
    #: ticket, the project was paused or restarted, or yardarm is closing.
    discard: bool = False
    reason: str = ""
    #: Where the run works: the ticket's worktree, or the shared workspace.
    cwd: str = ""
    #: Whether ``cwd`` is the ticket's own worktree and branch.
    own_branch: bool = False
    #: A fanned-out stage's runs, ``run`` unused; empty for a single run.
    parts: List[Part] = field(default_factory=list)
    #: The project's checks, once the testers passed: the run while it goes
    #: (so that stopping the task stops it), then how it went.
    checker: Optional[AgentRun] = None
    check: Optional[CheckRun] = None
    #: The start check, run after the checks (DB-050), and how to stop it.
    start: Optional[startcheck.StartResult] = None
    start_cancel: Optional[threading.Event] = None
    start_log: str = ""
    #: A test stage's files as they were before it ran, then what the
    #: testers changed (yardarm.guard).
    snapshot: Optional[guard.Snapshot] = None
    changes: Optional[guard.Changes] = None
    #: What the manual says of the program that is not so, tried on it
    #: after a docs ticket's reviewer passed it (yardarm.runcheck).
    manual_problems: List[str] = field(default_factory=list)

    @property
    def size(self) -> int:
        """How many agent runs this is."""
        return len(self.parts) or 1

    def agent_runs(self) -> List[AgentRun]:
        if self.parts:
            return [part.run for part in self.parts]
        return [self.run] if self.run is not None else []

    @property
    def label(self) -> str:
        """``run 4``, or ``runs 4-6`` for a fanned-out stage."""
        if len(self.parts) > 1:
            return f"runs {self.parts[0].number}-{self.parts[-1].number}"
        return f"run {self.number}"

    def what(self) -> str:
        """Which runs, for the screen: ``run 4``, or ``runs 4-6, 3 testers
        side by side``."""
        if self.checker is not None and self.check is None:
            return f"{self.label} passed; the project's checks are running"
        noun = {model.STAGE_REVIEW: "reviewers",
                model.STAGE_CHAPTER: "writers"}.get(self.stage, "testers")
        if len(self.parts) > 1:
            return f"{self.label}, {len(self.parts)} {noun} side by side"
        return self.label

    @property
    def key(self) -> Tuple[str, str]:
        return (self.project.slug, self.ticket_id or "#" + self.stage)

    def describe(self) -> str:
        what = self.ticket_id or self.stage
        return f"{what} {model.STAGE_VERBS.get(self.stage, self.stage)}"


class Engine:
    """Schedules, runs and settles agent runs for every project."""

    def __init__(self, workspace: Workspace, settings: Settings,
                 spawn: Callable[[Callable[[], None]], None] = _thread,
                 runner: Callable[..., AgentRun] = AgentRun) -> None:
        self.ws = workspace
        self.settings = settings
        self.lock = workspace.lock
        self.spawn = spawn
        self.runner = runner
        self.tasks: Dict[Tuple[str, str], Task] = {}
        #: Why no runs start just now, when an agent could not be started.
        self.problem = ""
        self.problem_until = 0.0
        #: Agents out of tokens, and when to try each again (DB-046).
        self.token_until: Dict[str, float] = {}
        #: How many times in a row each agent has run out of tokens.
        self.token_runs: Dict[str, int] = {}
        #: How many processes each project's agents have: slug -> n.
        self.process_counts: Dict[str, int] = {}
        #: How much memory all the agents' processes have, in bytes.
        self.process_memory = 0
        #: Why everything was stopped, until a project is started again.
        self.alarm = ""
        self._checked = 0.0
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._done = threading.Condition(self.lock)
        #: What the owner asked for in a motif, per project, while one is
        #: being suggested.
        self._motif_wishes: Dict[str, str] = {}

    # -- the scheduler thread -----------------------------------------------
    def start(self) -> None:
        self.recover()
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop,
                                        name="yardarm-engine", daemon=True)
        self._thread.start()

    def wake(self) -> None:
        self._wake.set()

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                self.check_processes()
                self.tick()
            except Exception as exc:          # never let the scheduler die
                for project in list(self.ws.projects.values()):
                    project.log("", LOG_ERROR, f"Scheduler error: {exc!r}")
                    break
            self._wake.wait(TICK_SECONDS)
            self._wake.clear()

    def shutdown(self, grace: float = SHUTDOWN_GRACE) -> None:
        """Stop scheduling, stop every run, and wait a while for them to end."""
        self._stop.set()
        self._wake.set()
        with self.lock:
            for task in list(self.tasks.values()):
                self._stop_task(task, "yardarm was closed")
        deadline = time.monotonic() + grace
        with self._done:
            while self.tasks and time.monotonic() < deadline:
                self._done.wait(0.1)
        if self._thread is not None:
            self._thread.join(timeout=2)
        # Nothing an agent started outlives yardarm.
        procs.stop(procs.root_tag(self.ws.root), grace=1.0)

    # -- the agents' processes --------------------------------------------------
    def check_processes(self, force: bool = False) -> None:
        """Count the agents' processes (every few seconds), and stop
        everything if together they pass ``max_processes``."""
        now = time.monotonic()
        every = PROCESS_CHECK_SECONDS if self.tasks or self.process_counts \
            else PROCESS_IDLE_SECONDS
        if not force and now - self._checked < every:
            return
        self._checked = now
        usage = procs.usage_by_project(self.ws.root)
        self.process_counts = {slug: u.processes for slug, u in usage.items()}
        self.process_memory = sum(u.memory for u in usage.values())
        limit = self.settings.max_processes
        total = sum(self.process_counts.values())
        if limit and total > limit:
            self.stop_all(f"the agents had {total} processes, over the "
                          f"limit of {limit} (max_processes in the settings)",
                          record=True)
            return
        machine = procs.total_memory()
        share = self.settings.max_memory
        if share and machine and self.process_memory > machine * share / 100:
            self.stop_all(
                f"the agents were using "
                f"{procs.human_bytes(self.process_memory)} of memory, over "
                f"{share}% of the machine's "
                f"{procs.human_bytes(machine)} (max_memory in the settings)",
                record=True)

    def process_total(self) -> int:
        return sum(self.process_counts.values())

    def stop_all(self, reason: str, record: bool = False
                 ) -> Tuple[int, int]:
        """Stop every run and pause every project; (runs, processes).

        Every process is frozen before any is killed, so a run that is
        starting copies of itself cannot outpace it.  With ``record``, what
        they were is written to a file in the projects folder first.
        """
        with self.lock:
            runs = 0
            for task in list(self.tasks.values()):
                if not task.discard:
                    runs += task.size
                self._stop_task(task, reason)
            for project in self.ws.projects.values():
                if project.state == model.RUNNING:
                    project.state = model.PAUSED
                    project.save()
                    project.log("", LOG_ERROR, f"Stopped and paused: {reason}")
            self.alarm = f"STOPPED: {reason}"
        path = os.path.join(self.ws.root, time.strftime(
            "process-snapshot-%Y%m%d-%H%M%S.txt")) if record else None
        stopped = procs.stop(procs.root_tag(self.ws.root), freeze=True,
                             record=path)
        if path and os.path.exists(path):
            with self.lock:
                for project in self.ws.projects.values():
                    project.log("", LOG_EVENT,
                                f"What the processes were: {path}")
        self.process_counts = {}
        self.process_memory = 0
        return runs, stopped

    def recover(self) -> None:
        """Clear runs a previous session left marked as going.

        A crash, or a quit that could not wait, leaves ``active`` set on a
        ticket.  The run is long gone; the ticket stays where it is, so the
        engine picks the work up again from the board as it stands.
        """
        left = procs.count_by_project(self.ws.root)
        if left:
            procs.stop(procs.root_tag(self.ws.root), grace=2.0)
            for project in self.ws.projects.values():
                n = left.get(project.slug, 0)
                if n:
                    project.log("", LOG_EVENT,
                                f"Stopped {plural(n, 'process', 'processes')}"
                                f" an earlier session's agents left running")
        with self.lock:
            for project in self.ws.projects.values():
                for ticket in project.tickets.values():
                    trials.mend(project, ticket)
                for ticket in [*project.tickets.values(),
                               *project.entrants.values()]:
                    if ticket.active is None:
                        continue
                    self._close_open_runs(ticket, "interrupted")
                    ticket.active = None
                    project.save_ticket(ticket)
                    project.log(ticket.id, LOG_EVENT,
                                "An interrupted run was cleared; the work "
                                "will be picked up again")
            if self.settings.git:
                for project in self.ws.projects.values():
                    self._tidy(project)

    def _tidy(self, project: Project) -> None:
        """Clear up git's leftovers for a project with no runs going; the
        caller holds the lock.  A cancelled ticket counts as live: its
        worktree and branch stay, so bringing it back loses nothing."""
        live = {t.id for t in project.tickets.values()
                if t.column != model.DONE}
        # An entrant's worktree goes on being the ticket's if it is chosen.
        live |= {e.id for e in project.entrants.values()
                 if not trials.gone(e)}
        for note in branches.tidy(project.workspace_dir,
                                  project.worktrees_dir, live):
            project.log("", LOG_EVENT, f"git tidy: {note}")

    # -- what is going on ------------------------------------------------------
    def tasks_for(self, project: Project) -> List[Task]:
        with self.lock:
            return [t for t in self.tasks.values() if t.project is project]

    def task_for(self, project: Project, ticket_id: str) -> Optional[Task]:
        with self.lock:
            own = self.tasks.get((project.slug, ticket_id))
            ticket = project.tickets.get(ticket_id)
            if own is not None or ticket is None:
                return own
            # While its sea trials go, an entrant's run is the ticket's.
            return next(iter(self._ticket_tasks(project, ticket)), None)

    def _ticket_tasks(self, project: Project, ticket: Ticket) -> List[Task]:
        """What is going on the ticket, its sea trials' entrants included;
        the caller holds the lock."""
        ids = [ticket.id] + [e.id for e in trials.sides(project, ticket)]
        return [self.tasks[project.slug, i] for i in ids
                if (project.slug, i) in self.tasks]

    def live(self) -> List[Task]:
        with self.lock:
            return [t for t in self.tasks.values() if not t.discard]

    def live_runs(self) -> int:
        """How many agent runs are going and wanted, each part of a
        fanned-out stage one."""
        return sum(task.size for task in self.live())

    def runs_going(self) -> int:
        """How many agent runs are going, stopped ones that have not ended
        yet included; the caller holds the lock."""
        return sum(task.size for task in self.tasks.values())

    def limit_for(self, project: Project) -> int:
        """How many of a project's tickets may be worked on at once."""
        return project.parallel or self.settings.project_parallel

    def review_on(self, project: Project) -> bool:
        """Whether the project's code tickets are reviewed after testing."""
        return self.settings.review if project.review is None \
            else project.review

    def design_review_on(self, project: Project) -> bool:
        """Whether the project's code tickets have their design reviewed
        before they are built (DB-042)."""
        return self.settings.design_review if project.design_review is None \
            else project.design_review

    def agent_for(self, project: Project, stage: str) -> str:
        """The agent a ticket's stage runs with: the project's own for that
        stage, else the settings' for that stage, else the project's agent,
        else the settings' default."""
        stage = WRITES_AS_BUILD.get(stage, stage)
        name = project.stage_agents.get(stage) \
            or self.settings.stage_agents.get(stage) or project.agent
        return self.settings.profile(name).name

    def runs_with(self, project: Project, ticket: Ticket, stage: str
                  ) -> Tuple[str, Optional[str]]:
        """The agent a ticket's stage runs with, and the model it must use
        if that is settled: an entrant's build is its own, and everything
        that judges it is the project's, the same for both (DB-060)."""
        if ticket.trial_of and stage == model.STAGE_IMPLEMENT:
            return (self.settings.profile(
                str(ticket.trial.get("agent") or "")).name,
                    str(ticket.trial.get("model") or ""))
        return self.agent_for(project, stage), None

    def fan_out_for(self, project: Project) -> int:
        """How many runs side by side one ticket's stage may use."""
        return max(1, min(MAX_FAN_OUT,
                          project.fan_out or self.settings.fan_out))

    def status(self) -> str:
        """The status line's summary of the engine."""
        text = f"Agents {self.live_runs()}/{self.settings.max_parallel}"
        total = self.process_total()
        if total:
            text += (f" {glyph('dot')} {total} proc "
                     f"{procs.human_bytes(self.process_memory)}")
        if self.problem and time.time() < self.problem_until:
            text = f"{self.problem}  {text}"
        waiting = self.tokens_waiting()
        if waiting:
            text = "Out of tokens: " + ", ".join(
                f"{agent} until {time.strftime('%H:%M', time.localtime(at))}"
                for agent, at in sorted(waiting.items())) + f"  {text}"
        if self.alarm:
            text = f"STOPPED  {text}"
        return text

    # -- scheduling ------------------------------------------------------------
    def tick(self) -> None:
        """One pass over every running project: start what may start."""
        with self.lock:
            now = time.time()
            for project in self.ws.projects.values():
                self._clear_trials(project)
            if now < self.problem_until:
                return
            self.problem = ""
            for project in self.ws.sorted_projects():
                if project.state == model.RUNNING:
                    self._schedule(project, now)

    def candidates(self, project: Project) -> List[Ticket]:
        """The tickets that could use a run, in the order they get one; a
        ticket a person holds is left out."""
        out: List[Ticket] = []
        entrants = sorted((e for t in project.tickets.values()
                           if self._on_trial(project, t)
                           for e in trials.sides(project, t)),
                          key=lambda e: (e.sort_key(), e.id))
        for column in (model.TESTING, model.IN_PROCESS, model.BACKLOG):
            out.extend(t for t in project.tickets_in(column)
                       if not t.held and not project.unfinished(t)
                       and trials.state(t) not in (trials.RUNNING,
                                                   trials.CHOOSE))
            out.extend(e for e in entrants if e.column == column)
        return out

    @staticmethod
    def stage_for(ticket: Ticket) -> str:
        if trials.state(ticket) == trials.JUDGING:
            return model.STAGE_JUDGE
        if ticket.is_docs:
            if ticket.column == model.TESTING:
                return model.STAGE_TEST
            if not ticket.whole_manual:
                return model.STAGE_IMPLEMENT
            if not model.outline_chapters(ticket.outline):
                return model.STAGE_OUTLINE
            # A small manual has one writer, who does it all (DB-052).
            if not manualsizes.small(manualsizes.of(ticket.outline)) \
                    and model.chapters_to_write(ticket):
                return model.STAGE_CHAPTER
            return model.STAGE_EDIT
        if ticket.design_in_review:
            return model.STAGE_DESIGN_REVIEW
        if not ticket.design_complete:
            return model.STAGE_DESIGN
        if ticket.column == model.TESTING:
            return model.STAGE_REVIEW if ticket.review_pending \
                else model.STAGE_TEST
        return model.STAGE_IMPLEMENT

    def _schedule(self, project: Project, now: float) -> None:
        self._wait_for_dependencies(project)
        self._retry_failed_tests(project)
        self._run_trials(project)
        if project.auto_approve:
            self._auto_approve(project)
        # max_parallel counts agent runs, a fanned-out stage's parts each;
        # the project's own limit counts its tickets.
        free = self.settings.max_parallel - self.runs_going()
        # A ticket on sea trials is one ticket, though two are at it.
        mine: Set[str] = set()
        for going in self.tasks.values():
            if going.project is project:
                worked = project.find(going.ticket_id)
                mine.add((worked.trial_of if worked else "") or going.key[1])
        for ticket in self.candidates(project):
            if free <= 0:
                return
            counts_as = ticket.trial_of or ticket.id
            if len(mine) >= self.limit_for(project) \
                    and counts_as not in mine:
                continue
            if (project.slug, ticket.id) in self.tasks:
                continue
            if ticket.retry_after > now:
                continue
            stage = self.stage_for(ticket)
            if stage == model.STAGE_REVIEW and not self.review_on(project):
                # Turned off while it waited: it has passed what is asked.
                project.move(ticket, model.REVIEW, model.AUTHOR_SYSTEM,
                             "passed testing; code review turned off")
                continue
            if stage == model.STAGE_DESIGN_REVIEW and \
                    not self.design_review_on(project):
                self._design_done(project, ticket,
                                  "Design complete; design review turned off")
                continue
            if self.runs_with(project, ticket, stage)[0] \
                    in self.tokens_waiting(now):
                continue
            if ticket.trial_of and not self._worktree(project, ticket,
                                                      sync=False)[1]:
                # Never in the shared workspace, where the two would meet.
                project.move(ticket, model.BLOCKED, model.AUTHOR_SYSTEM,
                             "it has no worktree of its own to work in")
                continue
            task = self._begin(project, ticket, stage, room=free)
            free -= task.size
            mine.add(counts_as)

    def _wait_for_dependencies(self, project: Project) -> None:
        """Park the tickets that cannot start yet, and bring back those that
        now can.

        A ticket to be worked on whose dependencies are not all finished
        waits in Blocked, marked as waiting; once every one of them is Done
        (or cancelled) it goes back to the column it came from by itself.
        A held ticket, or one with a run going, is left where it is.  The
        caller holds the lock.
        """
        for ticket in sorted(project.tickets.values(),
                             key=lambda t: t.number):
            if ticket.waiting:
                if ticket.column != model.BLOCKED:
                    ticket.waiting, ticket.wait_from = False, ""
                    project.save_ticket(ticket)
                    continue
                if project.unfinished(ticket):
                    continue
                back = ticket.wait_from or model.BACKLOG
                ticket.waiting, ticket.wait_from = False, ""
                finished = ", ".join(
                    f"{d} {model.column_title(project.tickets[d].column)}"
                    for d in ticket.depends_on if d in project.tickets)
                if ticket.is_docs and ticket.title == FOLLOW_UP_TITLE and \
                        not ticket.runs and not manual.has_chapters(
                            manual.load_book(project.manual_dir)):
                    # The first edition was cancelled: write it all.
                    ticket.whole_manual = True
                project.move(ticket, back, model.AUTHOR_SYSTEM,
                             f"what it waited for is finished ({finished})")
                continue
            if ticket.column not in model.WORK_COLUMNS or ticket.held \
                    or (project.slug, ticket.id) in self.tasks:
                continue
            waits = project.unfinished(ticket)
            if waits:
                ticket.waiting, ticket.wait_from = True, ticket.column
                project.move(ticket, model.BLOCKED, model.AUTHOR_SYSTEM,
                             f"waiting for {', '.join(waits)} to be Done")

    def set_dependencies(self, project: Project, ticket: Ticket,
                         wanted: List[str]) -> List[str]:
        """A person says which tickets this one depends on; what was left
        out, and why.  One that is not a ticket of the project, the ticket
        itself, or one that already waits on this ticket (which would leave
        both waiting for ever) is not kept."""
        notes: List[str] = []
        kept: List[str] = []
        with self.lock:
            for other in wanted:
                other = other.strip().upper()
                if not other or other in kept:
                    continue
                if other == ticket.id:
                    notes.append(f"{other} is this ticket")
                elif other not in project.tickets:
                    notes.append(f"{other} is not a ticket of "
                                 f"{project.name}")
                elif ticket.id in project.needs(other):
                    notes.append(f"{other} already waits for {ticket.id}")
                else:
                    kept.append(other)
            if kept != ticket.depends_on:
                ticket.depends_on = kept
                project.save_ticket(ticket)
                project.log(ticket.id, LOG_EVENT,
                            "Depends on " + (", ".join(kept) or "nothing"))
        self.wake()
        return notes

    def _auto_approve(self, project: Project) -> None:
        """Land every ticket in Review of a project that approves its own:
        merged and Done, or tested again on top of the workspace first, as a
        person's Done would.  A landing that fails sends the ticket back as
        it would for a person, and counts as an attempt, so a branch that
        will not merge ends in Blocked rather than going round for ever.
        The caller holds the lock."""
        for ticket in project.tickets_in(model.REVIEW):
            if (project.slug, ticket.id) in self.tasks or ticket.held:
                continue
            ticket.retry_after = 0.0
            column, why = self._land(project, ticket)
            if column == model.DONE:
                project.move(ticket, column, model.AUTHOR_SYSTEM,
                             "auto-approved: passed testing; merged")
                continue
            if column == model.IN_PROCESS:
                ticket.attempts += 1
                if ticket.attempts >= self.settings.max_attempts:
                    column = model.BLOCKED
                    why = (f"auto-approved, but it would not merge "
                           f"{plural(ticket.attempts, 'time')} ({why})")
            project.move(ticket, column, model.AUTHOR_SYSTEM,
                         f"auto-approved: {why}" if why else "auto-approved")

    # -- starting a run --------------------------------------------------------
    def _prompt(self, project: Project, ticket: Optional[Ticket],
                stage: str, own_branch: bool = False, cwd: str = "",
                share: Optional[prompts.Share] = None) -> str:
        requirements = project.requirements
        others = list(project.tickets.values())
        # As the stage's folder has them: a build may have changed them.
        rules = project.conventions(cwd)
        branch = ticket.id if ticket is not None else ""
        if ticket is not None and ticket.trial_of:
            ticket = trials.as_shown(project, ticket)
        if stage == model.STAGE_MOTIF:
            current = manual.load_motif(project.manual_dir)
            return prompts.motif_prompt(
                project.name, requirements,
                f"{current.name}: {current.description}" if current else "",
                self._motif_wishes.get(project.slug, ""))
        if stage == model.STAGE_SHIPSLOG:
            said, left_out = shipslog.evidence(shipslog.gather(others))
            log = shipslog.load(project)
            return prompts.shipslog_prompt(
                project.name, requirements, said, left_out,
                conventions=rules, most=shipslog.MOST_PROPOSED,
                fewest=shipslog.FEWEST_TICKETS, chars=shipslog.RULE_CHARS,
                accepted=[r["rule"] for r in shipslog.in_state(
                    log, shipslog.ACCEPTED)],
                rejected=[r["rule"] for r in shipslog.in_state(
                    log, shipslog.REJECTED)])
        if stage == model.STAGE_LAUNCH:
            return prompts.launch_prompt(project.name, requirements)
        if stage == model.STAGE_QUESTIONS:
            return prompts.questions_prompt(project.name, requirements,
                                            others, conventions=rules)
        if stage == model.STAGE_PLAN or ticket is None:
            return prompts.plan_prompt(project.name, requirements, others,
                                       conventions=rules)
        if stage == model.STAGE_JUDGE:
            return prompts.judge_prompt(
                project.name, requirements, ticket,
                [(branches.ticket_diff(project.workspace_dir, entrant.id),
                  entrant.findings) for entrant in self._judged(
                      project, ticket)], conventions=rules)
        if ticket.is_docs and stage == model.STAGE_CHAPTER:
            chapters = model.outline_chapters(ticket.outline)
            number = share[2][0] if share is not None else \
                (model.chapters_to_write(ticket) or [1])[0]
            return prompts.chapter_prompt(
                project.name, requirements, ticket, ticket.outline,
                chapters[number - 1], own_branch=own_branch,
                conventions=rules)
        if ticket.is_docs:
            folder = os.path.join(cwd or project.workspace_dir,
                                  manual.MANUAL_DIR)
            problems = manual.check(folder)
            book = manual.load_book(folder)
            size, form = manualsizes.of(book), manualsizes.form_of(book)
            if stage == model.STAGE_OUTLINE:
                return prompts.outline_prompt(
                    project.name, requirements, ticket, others, problems,
                    conventions=rules,
                    lines=self.program_lines(os.path.dirname(folder)))
            if stage == model.STAGE_EDIT:
                write = prompts.small_manual_prompt if manualsizes.small(
                    manualsizes.of(ticket.outline)) else prompts.edit_prompt
                return write(project.name, requirements, ticket, others,
                             problems, ticket.outline,
                             own_branch=own_branch, conventions=rules)
            cover = ""
            if ticket.title.startswith(manual.COVER_TITLE):
                motif = manual.load_motif(folder) or manual.MOTIFS[0]
                cover = prompts.cover_rules(_describe_motif(motif))
                problems += [p for p in manual.check_cover(folder, True)
                             if p not in problems]
            if stage == model.STAGE_TEST:
                return prompts.docs_review_prompt(project.name, requirements,
                                                  ticket, others, problems,
                                                  cover=cover,
                                                  conventions=rules,
                                                  size=size, form=form)
            return prompts.docs_write_prompt(project.name, requirements,
                                             ticket, others, problems,
                                             own_branch=own_branch,
                                             cover=cover,
                                             conventions=rules,
                                             size=size, form=form)
        if stage == model.STAGE_IMPLEMENT:
            return prompts.implement_prompt(project.name, requirements,
                                            ticket, others,
                                            own_branch=own_branch,
                                            check=project.checks,
                                            conventions=rules)
        if stage == model.STAGE_REVIEW:
            git = self.settings.git and own_branch
            diff = branches.ticket_diff(project.workspace_dir, branch) \
                if git else ""
            previous = _previous_findings(ticket, share)
            since = branches.diff_since(project.workspace_dir, branch,
                                        ticket.review_commit) \
                if git and previous and ticket.review_commit else ""
            return prompts.review_prompt(project.name, requirements, ticket,
                                         others, diff, share=share,
                                         conventions=rules,
                                         previous=previous, since=since)
        if stage == model.STAGE_DESIGN_REVIEW:
            return prompts.design_review_prompt(project.name, requirements,
                                                ticket, others,
                                                conventions=rules)
        if stage == model.STAGE_TEST:
            return prompts.test_prompt(project.name, requirements, ticket,
                                       others, share=share,
                                       check=project.checks,
                                       test_files=self.settings.test_files,
                                       conventions=rules)
        return prompts.design_prompt(
            project.name, requirements, ticket, others, conventions=rules,
            design_review=self.design_review_on(project))

    def _shares(self, project: Project, ticket: Optional[Ticket],
                stage: str, room: int) -> List[List[int]]:
        """How a stage's work is shared out among runs side by side: the
        acceptance criteria each tester checks, or [] for one run as ever.

        Only a code ticket's test fans out, into no more runs than
        ``fan_out``, the room left under ``max_parallel`` and its criteria.
        """
        if ticket is not None and stage == model.STAGE_CHAPTER:
            # A writer for each chapter, as many at once as there is room
            # for; the rest wait for the next round.
            waiting = model.chapters_to_write(ticket)
            count = max(1, min(self.fan_out_for(project), room, len(waiting)))
            return [[number] for number in waiting[:count]]
        if ticket is not None and not ticket.is_docs \
                and stage == model.STAGE_REVIEW:
            # Every focus is looked at, by as many reviewers as there is
            # room for: one reviewer may have them all.
            focuses = len(prompts.REVIEW_FOCUSES)
            return share_out(focuses, max(1, min(focuses, room)))
        if ticket is None or ticket.is_docs or stage != model.STAGE_TEST:
            return []
        count = len(model.as_items(ticket.design.get("acceptance_criteria")))
        parts = min(self.fan_out_for(project), room, count)
        return share_out(count, parts) if parts > 1 else []

    def _begin(self, project: Project, ticket: Optional[Ticket],
               stage: str, room: int = 1) -> Task:
        """Start a stage: one run, or for a fanned-out stage several side by
        side, no more than ``room``; the caller holds the lock."""
        owner = ticket.id if ticket is not None else stage
        directory = project.run_dir(owner)
        os.makedirs(directory, exist_ok=True)
        if ticket is not None:
            number = len(ticket.runs) + 1
        else:
            number = 1 + sum(1 for name in os.listdir(directory)
                             if name.endswith(".log"))
        writes = stage in WRITING_STAGES
        cwd, own_branch = project.workspace_dir, False
        if ticket is not None and (writes or stage in (
                model.STAGE_REVIEW, model.STAGE_OUTLINE)):
            # Brought up to date with the workspace before a build, never
            # while chapters are being written side by side.
            cwd, own_branch = self._worktree(
                project, ticket, sync=stage in (
                    model.STAGE_IMPLEMENT, model.STAGE_OUTLINE,
                    model.STAGE_EDIT) and not ticket.trial_of)
        agent, settled = self.runs_with(project, ticket, stage) \
            if ticket is not None else (project.agent, None)
        profile = self.settings.profile(agent)
        shares = self._shares(project, ticket, stage, room)
        chosen_model = settled if settled is not None else models.choose(
            profile, model.STAGE_REVIEW if stage == model.STAGE_JUDGE
            else stage,
            model.complexity_of(ticket) if ticket is not None else "")
        now = time.time()
        if ticket is not None and ticket.column == model.BACKLOG and \
                stage in (model.STAGE_IMPLEMENT, model.STAGE_OUTLINE,
                          model.STAGE_CHAPTER, model.STAGE_EDIT):
            project.move(ticket, model.IN_PROCESS, model.AUTHOR_SYSTEM,
                         "picked up")
        started: List[Tuple[int, AgentRun, Optional[prompts.Share]]] = []
        for index, criteria in enumerate(shares or [None]):
            n = number + index
            share = (index + 1, len(shares), criteria) \
                if criteria is not None else None
            base = os.path.join(directory, f"{n:02d}-{stage}")
            prompt = self._prompt(project, ticket, stage, own_branch, cwd,
                                  share)
            with open(base + ".prompt.md", "w", encoding="utf-8") as handle:
                handle.write(prompt)
            argv = profile.argv(writes, {
                "last_message": base + ".result.md",
                "workspace": cwd,
                "project": project.path,
                "ticket": owner,
                "stage": stage,
            }, chosen_model)
            if ticket is not None:
                record: Dict[str, Any] = {
                    "n": n, "stage": stage, "agent": profile.name,
                    "started": now, "ended": None, "outcome": "running",
                    "log": os.path.relpath(base + ".log", project.path),
                }
                if chosen_model:
                    record["model"] = chosen_model
                if share is not None:
                    record.update(part=share[0], parts=share[1],
                                  criteria=share[2])
                ticket.runs.append(record)
            prefix = f"[{share[0]}/{share[1]}] " if share is not None else ""

            def on_line(line: str, prefix: str = prefix) -> None:
                project.log(owner if ticket is not None else stage,
                            LOG_AGENT, prefix + line)

            run = self.runner(argv, cwd, prompt, base + ".log",
                              final_path=base + ".result.md",
                              on_line=on_line,
                              timeout=self.settings.timeout_minutes * 60,
                              output=profile.output,
                              tag=procs.run_tag(self.ws.root, project.slug),
                              nice=self.settings.nice,
                              max_processes=self.settings.max_processes,
                              key_file=profile.key_file,
                              key_env=profile.key_env)
            started.append((n, run, share))
        task = Task(project=project, ticket_id=ticket.id if ticket else "",
                    stage=stage, number=number, agent=profile.name,
                    run=None if shares else started[0][1], started=now,
                    cwd=cwd, own_branch=own_branch,
                    parts=[Part(n, run, share, stage=stage)
                           for n, run, share in started
                           if share is not None])
        if ticket is not None:
            ticket.active = {"stage": stage, "started": now, "run": number,
                             "agent": profile.name}
            if shares:
                ticket.active["runs"] = [n for n, _, _ in started]
            project.save_ticket(ticket)
        verb = model.STAGE_VERBS[stage].capitalize()
        project.log(owner if ticket is not None else "",
                    LOG_EVENT, f"{verb} started with {profile.name} "
                               + (f"on {chosen_model} " if chosen_model else "")
                               + f"({task.what()})")
        self.tasks[task.key] = task
        self.spawn(lambda: self._execute(task))
        return task

    def _worktree(self, project: Project, ticket: Ticket,
                  sync: bool = True) -> Tuple[str, bool]:
        """Where a ticket's build or test runs: (directory, own branch).

        With git on, that is the ticket's own worktree; if git cannot make
        one, the run falls back to the shared workspace, and the log says
        why.  The caller holds the lock.
        """
        repo = project.workspace_dir
        if not self.settings.git or not branches.available(repo):
            return repo, False
        path, note = branches.open_worktree(
            repo, project.worktree_dir(ticket.id), ticket.id, sync=sync)
        if not path:
            project.log(ticket.id, LOG_ERROR,
                        f"No worktree for the ticket ({note}); working in "
                        f"the shared workspace")
            return repo, False
        if note.startswith("CONFLICT "):
            files = note[len("CONFLICT "):]
            project.comment(ticket, model.AUTHOR_SYSTEM,
                            f"Bringing this branch up to date with "
                            f"{branches.base_branch(repo)} conflicted in: "
                            f"{files}. Resolve the conflict markers in those "
                            f"files first, keeping what both sides meant.",
                            stage=model.STAGE_IMPLEMENT)
            project.log(ticket.id, LOG_EVENT,
                        f"git: merge conflict in {files}, left for the agent")
        elif note:
            project.log(ticket.id, LOG_EVENT, f"git: {note}")
        if note.startswith("new branch ") or sync and not note:
            ticket.run_base = project.merged_run    # it now holds that work
        return path, True

    def _execute(self, task: Task) -> None:
        """A stage's thread: run it, then settle the result under the lock."""
        if task.stage == model.STAGE_TEST and task.ticket_id:
            self._take_snapshot(task)
        if task.parts:
            self._run_parts(task)
            result = RunResult()              # each part keeps its own
        else:
            assert task.run is not None
            try:
                result = task.run.run()
            except Exception as exc:          # the runner itself broke
                result = RunResult(error=f"run failed: {exc!r}")
        if task.snapshot is not None:
            if task.discard:
                task.snapshot.close()
            else:
                task.changes = guard.check_tester(task.snapshot,
                                                  self.settings.test_files)
            task.snapshot = None
        if task.stage == model.STAGE_TEST and task.ticket_id:
            try:
                self._run_checks(task, result)
            except Exception as exc:          # never lose the run over it
                task.project.log(task.ticket_id, LOG_ERROR,
                                 f"Could not run the project's checks: "
                                 f"{exc!r}")
            try:
                self._run_start(task, result)
            except Exception as exc:          # never lose the run over it
                task.project.log(task.ticket_id, LOG_ERROR,
                                 f"Could not try starting the program: "
                                 f"{exc!r}")
            try:
                self._try_manual(task, result)
            except Exception as exc:
                task.project.log(task.ticket_id, LOG_ERROR,
                                 f"Could not try the manual's commands: "
                                 f"{exc!r}")
        after: Optional[Callable[[], None]] = None
        with self.lock:
            try:
                after = self._finish(task, result)
            except Exception as exc:
                task.project.log(task.ticket_id, LOG_ERROR,
                                 f"Could not record the run's result: {exc!r}")
            finally:
                self.tasks.pop(task.key, None)
                self._done.notify_all()
        if after is not None:
            try:
                after()
            except Exception as exc:
                task.project.log(task.ticket_id, LOG_ERROR,
                                 f"After the run: {exc!r}")
        self.wake()

    def _try_manual(self, task: Task, result: RunResult) -> None:
        """After a docs ticket's reviewer passed it, try the commands the
        manual shows on the program (yardarm.runcheck).  Not under the
        lock: it runs the program."""
        project = task.project
        with self.lock:
            ticket = project.find(task.ticket_id)
            if ticket is None or not ticket.is_docs or task.discard or \
                    not result.ok:
                return
            if prompts.read_verdict(result.final, result.said)[0] != "PASS":
                return
            directory = task.cwd or project.workspace_dir
            found = launch.resolve_ticket(project, ticket, directory)
        task.manual_problems = runcheck.check_commands(
            os.path.join(directory, manual.MANUAL_DIR), directory,
            found.command if found else "")

    def _take_snapshot(self, task: Task) -> None:
        """Before a code ticket's test, note its files, so that what the
        testers change can be told apart afterwards.  Not under the lock."""
        project = task.project
        with self.lock:
            ticket = project.find(task.ticket_id)
            if ticket is None or ticket.is_docs or task.discard:
                return
            directory = task.cwd or project.workspace_dir
        try:
            task.snapshot = guard.Snapshot(directory).take()
        except guard.GuardError as exc:
            with self.lock:
                project.log(task.ticket_id, LOG_ERROR,
                            f"The tester's changes cannot be checked: {exc}")

    def _run_checks(self, task: Task, result: RunResult) -> None:
        """Once every tester has passed a code ticket, run the project's own
        checks in its worktree, as an agent is run: at low priority, under
        the process limits and a timeout.  Not under the lock."""
        project = task.project
        with self.lock:
            ticket = project.find(task.ticket_id)
            if ticket is None or ticket.is_docs or task.discard \
                    or (task.changes is not None and task.changes.outside):
                return
            results = [p.result for p in task.parts] if task.parts \
                else [result]
            passed = True
            for each in results:
                if each is None:
                    passed = False
                    continue
                # Learn the command first: the first tester to say it.
                rest, command = prompts.parse_check(each.final)
                if command:
                    project.set_check_command(command, ticket.id)
                verdict = prompts.read_verdict(
                    prompts.parse_run(rest)[0],
                    prompts.parse_check(prompts.parse_run(each.said)[0])[0])[0]
                if verdict != "PASS" or each.cancelled \
                        or each.exit_code not in (0, None):
                    passed = False
            command = project.checks
            if not passed or not command:
                return
            directory = project.run_dir(ticket.id)
            base = os.path.join(directory, f"{task.number:02d}-check")
            with open(base + ".prompt.md", "w", encoding="utf-8") as handle:
                handle.write(f"# The project's checks\n\n    {command}\n")
            cwd = task.cwd or project.workspace_dir
            ticket_id = ticket.id

            def run(argv: List[str], log: str) -> RunResult:
                """Run one command as the checks are run, stoppably."""
                checker = self.runner(
                    argv, cwd, "", log,
                    on_line=lambda line: project.log(ticket_id, LOG_AGENT,
                                                     "[check] " + line),
                    timeout=self.settings.check_minutes * 60,
                    tag=procs.run_tag(self.ws.root, project.slug),
                    nice=self.settings.nice,
                    max_processes=self.settings.max_processes)
                task.checker = checker
                try:
                    return checker.run()
                except Exception as exc:          # the runner itself broke
                    return RunResult(error=f"run failed: {exc!r}")

            if ticket.active is not None:
                ticket.active["checking"] = command
            project.log(ticket.id, LOG_EVENT,
                        f"Testing passed; running the project's checks: "
                        f"{command}")
        began = time.monotonic()
        outcome = run(["/bin/sh", "-c", command], base + ".log")
        note = ""
        tools = [] if outcome.ok or outcome.cancelled or outcome.timed_out \
            or outcome.missing else missing_tools(outcome.tail, command)
        venv = os.path.join(cwd, ".venv")
        if tools and not task.discard \
                and (".venv" in command or os.path.isdir(venv)):
            note = self._install_tools(project, ticket_id, cwd, tools,
                                       base, run)
            if note.startswith("installed") and not task.discard:
                with open(base + ".log", "a", encoding="utf-8") as handle:
                    handle.write(f"\n# yardarm {note}\n\n")
                outcome = run(["/bin/sh", "-c", command], base + ".again.log")
                base += ".again"
        task.check = CheckRun(command, outcome, time.monotonic() - began,
                              os.path.relpath(base + ".log", project.path),
                              note)

    def _testers_passed(self, task: Task, result: RunResult) -> bool:
        """Whether every tester of a test run said PASS and ended well."""
        results = [p.result for p in task.parts] if task.parts else [result]
        for each in results:
            if each is None or each.cancelled \
                    or each.exit_code not in (0, None):
                return False
            verdict = prompts.read_verdict(
                prompts.parse_run(prompts.parse_check(each.final)[0])[0],
                prompts.parse_check(prompts.parse_run(each.said)[0])[0])[0]
            if verdict != "PASS":
                return False
        return True

    def _run_start(self, task: Task, result: RunResult) -> None:
        """Once the testers and the project's checks have passed a code
        ticket, try the project's run command the way a person runs it, on
        a clean copy of the ticket's files (DB-050).  Not under the lock."""
        project = task.project
        with self.lock:
            ticket = project.find(task.ticket_id)
            if not self.settings.start_check or ticket is None \
                    or ticket.is_docs or task.discard \
                    or (task.changes is not None and task.changes.outside) \
                    or (task.check is not None and not task.check.ok) \
                    or not self._testers_passed(task, result):
                return
            cwd = task.cwd or project.workspace_dir
            found = launch.resolve_ticket(project, ticket, cwd)
            if found is None:
                project.log(ticket.id, LOG_EVENT,
                            "No run command yet, so the program was not "
                            "tried")
                return
            command = found.command
            words = command.split()
            if words and words[0] in runcheck.OPENERS:
                return                    # opens a file in its application
            base = os.path.join(project.run_dir(ticket.id),
                                f"{task.number:02d}-start")
            with open(base + ".prompt.md", "w", encoding="utf-8") as handle:
                handle.write(f"# Starting the program as a person would\n\n"
                             f"    {command}\n\nOn a clean copy of the "
                             f"ticket's files ({found.why}).\n")
            task.start_cancel = threading.Event()
            if ticket.active is not None:
                ticket.active["starting"] = command
            project.log(ticket.id, LOG_EVENT,
                        f"Trying the program as a person starts it, on a "
                        f"clean copy: {command}")
            tag = procs.run_tag(self.ws.root, project.slug)
        limit = procs.user_tasks() + procs.headroom(
            self.settings.max_processes) if self.settings.max_processes \
            else 0
        task.start = startcheck.check(
            command, cwd, base + ".log",
            minutes=self.settings.start_minutes,
            quiet=self.settings.start_quiet_seconds, tag=tag,
            nice=self.settings.nice, limit=limit,
            cancel=task.start_cancel)
        task.start_log = os.path.relpath(base + ".log", project.path)

    def _start_failed(self, project: Project, ticket: Ticket, task: Task,
                      summary: str) -> bool:
        """Record the start check and send the ticket back if the program
        did not start; whether it did not."""
        start = task.start
        if start is None or start.cancelled:
            return False
        ticket.checks.append({
            "time": time.time(), "kind": "start",
            "command": start.command, "exit": start.exit_code,
            "how": start.how, "seconds": round(start.seconds, 1),
            "outcome": "passed" if start.ok else "failed",
            "after": "the re-test before merging" if ticket.land_on_pass
            else "testing", "runs": task.label, "log": task.start_log,
        })
        if start.ok:
            project.log(ticket.id, LOG_OK,
                        f"The program starts as a person starts it "
                        f"({start.command}: {start.how}, "
                        f"{_seconds(start.seconds)})")
            return False
        output = "\n".join("    " + line for line in start.tail(CHECK_TAIL)) \
            or "    (no output)"
        detail = (f"the tests and checks passed, but the program does not "
                  f"start the way a person starts it: `{start.command}`, run "
                  f"from a clean copy of the ticket's files (as merged: no "
                  f".venv, node_modules or other setup that is not in the "
                  f"project), {start.how}")
        self._test_failed(
            project, ticket, task, detail,
            f"Make that command work from a fresh checkout on this machine, "
            f"with what it has (python3 here may be older than the one you "
            f"used): it must set up whatever it needs, then start the "
            f"program, which must exit with status 0 or keep running. Or "
            f"give a better one on a YARDARM-RUN: line. The last lines of "
            f"its output ({task.start_log}):\n\n{output}"
            + (f"\n\nThe tester said:\n{summary}" if summary else ""),
            heading="The program did not start", author=model.AUTHOR_SYSTEM,
            kind="start")
        return True

    def _install_tools(self, project: Project, ticket_id: str, cwd: str,
                       tools: List[str], base: str,
                       run: Callable[[List[str], str], RunResult]) -> str:
        """Install the check tools the project's checks found missing into
        its own .venv, making the .venv if there is none (DB-045); what was
        done, starting "installed" if it worked."""
        names = ", ".join(tools)
        python = os.path.join(cwd, ".venv", "bin", "python")
        log = base + ".install.log"
        if not os.path.exists(python):
            project.log(ticket_id, LOG_EVENT,
                        "The project's checks need a .venv it does not have; "
                        "making one")
            made = run([VENV_PYTHON or sys.executable, "-m", "venv", ".venv"],
                       log)
            if not made.ok or not os.path.exists(python):
                why = made.failure() if not made.ok else "no .venv/bin/python"
                project.log(ticket_id, LOG_ERROR,
                            f"Could not make the project's .venv: {why}")
                return (f"could not make a .venv to install {names} into "
                        f"({why})")
        project.log(ticket_id, LOG_EVENT,
                    f"The project's checks failed for want of {names}; "
                    f"installing {'it' if len(tools) == 1 else 'them'} "
                    f"into .venv and running the checks again")
        done = run([python, "-m", "pip", "install",
                    "--disable-pip-version-check", *tools],
                   base + ".install.log")
        if not done.ok:
            last = next((line.strip() for line in
                         reversed(done.tail.split("\n")) if line.strip()),
                        "")
            why = done.failure() + (f": {last}" if last else "")
            project.log(ticket_id, LOG_ERROR,
                        f"Could not install {names} into .venv: {why}")
            return (f"could not install {names} into .venv ({why}); the "
                    f"build must install {'it' if len(tools) == 1 else 'them'}"
                    f" itself, listed with the project's development "
                    f"dependencies")
        project.log(ticket_id, LOG_OK, f"Installed {names} into .venv")
        return f"installed {names} into .venv and ran the checks again"

    def _run_parts(self, task: Task) -> None:
        """Run a fanned-out stage's parts side by side and wait for them all.

        Each part's tokens are counted the moment it ends; once the ticket is
        past its cap, the parts still going are stopped.
        """
        def one(part: Part) -> None:
            try:
                result = part.run.run()
            except Exception as exc:          # the runner itself broke
                result = RunResult(error=f"run failed: {exc!r}")
            with self.lock:
                part.result = result
                try:
                    self._part_ended(task, part)
                except Exception as exc:
                    task.project.log(task.ticket_id, LOG_ERROR,
                                     f"Could not record run {part.number}: "
                                     f"{exc!r}")

        threads = [threading.Thread(target=one, args=(part,), daemon=True,
                                    name="yardarm-part")
                   for part in task.parts]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()

    def _part_ended(self, task: Task, part: Part) -> None:
        """Count a part's tokens, and stop the rest past the ticket's cap;
        the caller holds the lock."""
        project = task.project
        ticket = project.find(task.ticket_id)
        if ticket is None or part.result is None:
            return
        self._record_usage(project, ticket, part.number, part.result)
        cap = self.settings.ticket_tokens
        if not cap or task.discard or self._spent(project, ticket) < cap:
            return
        going = [p for p in task.parts if p.result is None]
        if going:
            project.log(ticket.id, LOG_EVENT,
                        f"Over the token cap: stopping the other "
                        f"{plural(len(going), 'tester')}")
            for other in going:
                other.run.cancel()

    # -- settling a run --------------------------------------------------------
    @staticmethod
    def _close_run(ticket: Ticket, number, outcome: str) -> None:
        for run in reversed(ticket.runs):
            if run.get("n") == number and run.get("ended") is None:
                run["ended"] = time.time()
                run["outcome"] = outcome
                return

    @staticmethod
    def _close_open_runs(ticket: Ticket, outcome: str) -> None:
        """Close every run still marked as going: all of a stage's parts."""
        for run in ticket.runs:
            if run.get("ended") is None:
                run["ended"] = time.time()
                run["outcome"] = outcome

    def _finish(self, task: Task, result: RunResult
                ) -> Optional[Callable[[], None]]:
        project = task.project
        if not task.ticket_id and result.usage.reported:
            project.add_usage(result.usage)
        if task.stage == model.STAGE_LAUNCH:
            self._finish_launch(task, result)
            return None
        if not task.ticket_id:
            if task.stage == model.STAGE_MOTIF:
                return self._finish_motif(task, result)
            if task.stage == model.STAGE_SHIPSLOG:
                self._finish_shipslog(task, result)
                return None
            if task.stage == model.STAGE_QUESTIONS:
                return self._finish_questions(task, result)
            return self._finish_plan(task, result)
        ticket = project.find(task.ticket_id)
        if ticket is None:
            return None
        ticket.active = None
        if task.parts:
            after = self._settle_parts(project, ticket, task)
        else:
            self._record_usage(project, ticket, task.number, result)
            after = self._settle(project, ticket, task, result)
        self._hold_to_cap(project, ticket)
        return after

    def _record_usage(self, project: Project, ticket: Ticket, number: int,
                      result: RunResult) -> None:
        if not result.usage.reported:
            return
        for run in reversed(ticket.runs):
            if run.get("n") == number:
                run["usage"] = result.usage.to_dict()
                break
        price = self.settings.price(result.usage)
        project.log(ticket.id, LOG_EVENT,
                    f"Run {number} used {tokens(result.usage.tokens)} "
                    f"tokens" + (f" ({tokens(result.usage.cached)} cached)"
                                 if result.usage.cached else "")
                    + (f", ${price:.2f}" if price else "")
                    + f"; the ticket so far {tokens(ticket.usage.tokens)}")

    @staticmethod
    def _spent(project: Project, ticket: Ticket) -> int:
        """The tokens that count against the ticket's cap; an entrant's
        count against the ticket's it is an entrant of."""
        ticket = project.tickets.get(ticket.trial_of) or ticket
        return project.ticket_usage(ticket).tokens - ticket.budget_from

    def _hold_to_cap(self, project: Project, ticket: Ticket) -> None:
        """Block a ticket that has used up its tokens: no more runs on it
        until a person moves it on."""
        cap = self.settings.ticket_tokens
        spent = self._spent(project, ticket)
        ticket = project.tickets.get(ticket.trial_of) or ticket
        if not cap or ticket.column not in model.WORK_COLUMNS \
                or spent < cap:
            return
        for task in self._ticket_tasks(project, ticket):
            self._stop_task(task, f"{ticket.id} is over its token cap")
        ticket.land_on_pass = False
        project.comment(ticket, model.AUTHOR_SYSTEM,
                        f"This ticket has used {tokens(spent)} tokens, over "
                        f"its cap of {tokens(cap)} (ticket_tokens in the "
                        f"settings). It is held in Blocked so it uses no "
                        f"more: look at its runs, add a note if it needs "
                        f"steering, and move it back to carry on with a "
                        f"fresh allowance.")
        project.move(ticket, model.BLOCKED, model.AUTHOR_SYSTEM,
                     f"over its token cap ({tokens(spent)} of {tokens(cap)})")

    def tokens_waiting(self, now: Optional[float] = None) -> Dict[str, float]:
        """The agents out of tokens just now, and when each is tried
        again."""
        now = time.time() if now is None else now
        return {agent: at for agent, at in self.token_until.items()
                if at > now}

    def _tokens_out(self, project: Project, where: str, agent: str,
                    line: str, again: bool = True) -> float:
        """An agent ran out of tokens: leave it until they are back, by
        what it said or a growing wait, without counting a failed attempt
        (DB-046); when it is tried again."""
        runs = self.token_runs.get(agent, 0) + 1
        self.token_runs[agent] = runs
        said = token_wait(line)
        wait = min(said + 60.0, TOKEN_WAIT_MOST) if said is not None \
            else TOKEN_WAITS[min(runs, len(TOKEN_WAITS)) - 1]
        at = max(self.token_until.get(agent, 0.0), time.time() + wait)
        self.token_until[agent] = at
        project.log(where, LOG_EVENT,
                    f"{agent} is out of tokens ({line}); "
                    + (f"its runs wait until "
                       f"{time.strftime('%H:%M', time.localtime(at))} and "
                       f"are then tried again. Not counted as a failed "
                       f"attempt." if again else
                       f"ask again after "
                       f"{time.strftime('%H:%M', time.localtime(at))}."))
        self.wake()
        return at

    def _tokens_back(self, agent: str) -> None:
        """A run of the agent ended other than out of tokens."""
        self.token_runs.pop(agent, None)
        self.token_until.pop(agent, None)

    def _settle(self, project: Project, ticket: Ticket, task: Task,
                result: RunResult) -> Optional[Callable[[], None]]:
        """Act on a ticket's run: move it on, send it back, or retry."""
        if task.discard or result.cancelled:
            self._close_run(ticket, task.number, "stopped")
            project.save_ticket(ticket)
            project.log(ticket.id, LOG_EVENT, "Run stopped"
                        + (f": {task.reason}" if task.reason else ""))
            return None
        if result.missing:
            self._close_run(ticket, task.number, "could not start")
            project.save_ticket(ticket)
            self.problem = f"{task.agent} could not start"
            self.problem_until = time.time() + MISSING_BACKOFF
            hint = ("Put the key in that file (≡ > Ollama cloud saves it)"
                    if result.error.startswith("no API key") else
                    f"Is {task.agent} installed and on the PATH?")
            project.log(ticket.id, LOG_ERROR,
                        f"{result.error}. {hint} Trying again in "
                        f"{int(MISSING_BACKOFF)}s.")
            return None
        line = out_of_tokens(result)
        if line:
            self._close_run(ticket, task.number, "out of tokens")
            ticket.retry_after = self._tokens_out(project, ticket.id,
                                                  task.agent, line)
            project.save_ticket(ticket)
            return None
        self._tokens_back(task.agent)
        if task.stage == model.STAGE_DESIGN:
            self._finish_design(project, ticket, task, result)
            return None
        if task.stage == model.STAGE_DESIGN_REVIEW:
            self._finish_design_review(project, ticket, task, result)
            return None
        if task.stage == model.STAGE_JUDGE:
            self._finish_judge(project, ticket, task, result)
            return None
        if task.stage in (model.STAGE_IMPLEMENT, model.STAGE_EDIT):
            self._finish_implement(project, ticket, task, result)
            return None
        if task.stage == model.STAGE_OUTLINE:
            self._finish_outline(project, ticket, task, result)
            return None
        return self._finish_test(project, ticket, task, result)

    def _fail(self, project: Project, ticket: Ticket, task: Task,
              reason: str, stay: bool = True) -> None:
        """Count a failed attempt: retry later, or give up to Blocked."""
        ticket.attempts += 1
        project.comment(ticket, model.AUTHOR_SYSTEM,
                        f"{task.label.capitalize()} ({task.stage}) failed: "
                        f"{reason}", stage=task.stage)
        if ticket.attempts >= self.settings.max_attempts:
            project.move(ticket, model.BLOCKED, model.AUTHOR_SYSTEM,
                         f"gave up after {plural(ticket.attempts, 'attempt')}"
                         f"; last: {reason}")
            return
        wait = backoff(ticket.attempts)
        ticket.retry_after = time.time() + wait
        project.save_ticket(ticket)
        project.log(ticket.id, LOG_ERROR,
                    f"{task.stage.capitalize()} failed (attempt "
                    f"{ticket.attempts} of {self.settings.max_attempts}): "
                    f"{reason}. Retrying in {int(wait)}s.")

    def _finish_design(self, project: Project, ticket: Ticket, task: Task,
                       result: RunResult) -> None:
        design, question = prompts.parse_design(result.final)
        if not design:
            reason = result.failure() if not result.ok else \
                "the answer held no design document (one JSON object)"
            self._close_run(ticket, task.number, "failed")
            self._design_shortfall(project, ticket, task, reason,
                                   list(ticket.design_problems))
            return
        merged = dict(ticket.design)
        for key, value in design.items():
            if value:
                merged[key] = value
        ticket.design = merged
        rated = prompts.parse_complexity(result.final)
        if rated:
            ticket.complexity = rated
        problems = model.design_problems(merged)
        self._close_run(ticket, task.number,
                        "complete" if not problems else "short")
        if question:
            ticket.design_problems = problems
            ticket.design_status = (self._cleared(project) if not problems
                                    else model.DESIGN_PENDING)
            project.comment(ticket, model.AUTHOR_AGENT,
                            f"The design needs a decision: {question}",
                            stage=task.stage)
            project.move(ticket, model.BLOCKED, model.AUTHOR_SYSTEM,
                         "the design needs a decision")
            return
        if not problems:
            if self._cleared(project) == model.DESIGN_REVIEW:
                # Its attempts count on: a design that the review keeps
                # sending back ends in Blocked, as one short of its bars does.
                ticket.design_status = model.DESIGN_REVIEW
                ticket.design_problems = []
                ticket.retry_after = 0.0
                project.save_ticket(ticket)
                project.log(ticket.id, LOG_OK, "Design document complete: "
                            "every field filled in; the design review is next")
                return
            self._design_done(project, ticket, "Design document complete: "
                                               "every field filled in")
            return
        self._design_shortfall(project, ticket, task,
                               f"{plural(len(problems), 'field')} still "
                               f"short", problems)

    def _cleared(self, project: Project) -> str:
        """What a design that clears its bars becomes: one for the design
        review, or complete when the project has none."""
        return model.DESIGN_REVIEW if self.design_review_on(project) \
            else model.DESIGN_COMPLETE

    def _design_done(self, project: Project, ticket: Ticket,
                     note: str) -> None:
        """The design is complete: the ticket is built next."""
        ticket.design_status = model.DESIGN_COMPLETE
        ticket.design_problems = []
        ticket.design_attempts = 0
        ticket.retry_after = 0.0
        project.save_ticket(ticket)
        project.log(ticket.id, LOG_OK, note)

    def _finish_design_review(self, project: Project, ticket: Ticket,
                              task: Task, result: RunResult) -> None:
        """Act on the design review: a blocking finding sends the design
        back to its author, counting as a design attempt; with none the
        design is complete, the other findings kept on the ticket."""
        parsed = prompts.parse_review(result.final) if result.ok else None
        if parsed is None:
            reason = result.failure() if not result.ok else \
                ("the design reviewer gave no findings as a JSON object; "
                 + prompts.no_verdict(result.final))
            self._close_run(ticket, task.number, "failed")
            self._design_review_failed(project, ticket, task, reason)
            return
        findings, summary = parsed
        blocking = [f for f in findings if f["blocking"]]
        ticket.design_findings = [dict(f, time=time.time())
                                  for f in findings]
        self._close_run(ticket, task.number,
                        "changes asked" if blocking else "approved")
        listing = "\n".join(_finding_line(f) for f in
                            blocking + [f for f in findings
                                        if not f["blocking"]])
        body = "\n\n".join(part for part in (summary, listing) if part)
        if blocking:
            project.comment(ticket, model.AUTHOR_AGENT,
                            f"Design review asked for changes "
                            f"({plural(len(blocking), 'blocking finding')})."
                            + (f"\n\n{body}" if body else ""),
                            stage=task.stage)
            self._design_shortfall(
                project, ticket, task,
                f"the design review found "
                f"{plural(len(blocking), 'blocking problem')}",
                [f"Design review: {_where(f)}{f['problem']}"
                 for f in blocking], reviewed=True)
            return
        project.comment(ticket, model.AUTHOR_AGENT,
                        "Design review passed"
                        + (f" ({plural(len(findings), 'note')}, none "
                           f"blocking)" if findings else "") + "."
                        + (f"\n\n{body}" if body else ""),
                        stage=task.stage)
        self._design_done(project, ticket,
                          f"Design review passed by {task.agent}")

    def _design_review_failed(self, project: Project, ticket: Ticket,
                              task: Task, reason: str) -> None:
        """The design review could not be done: tried again after a wait,
        counting as a design attempt, until Blocked."""
        ticket.design_attempts += 1
        limit = self.settings.design_attempts
        if ticket.design_attempts >= limit:
            project.comment(ticket, model.AUTHOR_SYSTEM,
                            f"The design review could not be done after "
                            f"{plural(ticket.design_attempts, 'attempt')}; "
                            f"the last: {reason}. Move the ticket back to "
                            f"Backlog to try again, or turn the design "
                            f"review off for the project (Project > Design "
                            f"review).", stage=task.stage)
            project.move(ticket, model.BLOCKED, model.AUTHOR_SYSTEM,
                         "the design review could not be done")
            return
        wait = backoff(ticket.design_attempts)
        ticket.retry_after = time.time() + wait
        project.save_ticket(ticket)
        project.log(ticket.id, LOG_ERROR,
                    f"Design review failed (attempt {ticket.design_attempts} "
                    f"of {limit}): {reason}. Retrying in {int(wait)}s.")

    def _design_shortfall(self, project: Project, ticket: Ticket, task: Task,
                          reason: str, problems: List[str],
                          reviewed: bool = False) -> None:
        ticket.design_status = model.DESIGN_PENDING
        ticket.design_problems = problems
        ticket.design_attempts += 1
        limit = self.settings.design_attempts
        if ticket.design_attempts >= limit:
            listed = "\n".join(f"- {p}" for p in problems) or f"- {reason}"
            project.comment(ticket, model.AUTHOR_SYSTEM,
                            (f"The design review still has blocking findings "
                             f"after {plural(ticket.design_attempts, 'attempt')}"
                             f":\n{listed}\nEdit the design yourself (Ticket "
                             f"> Edit design field: what you write is taken as "
                             f"it is) or add a note and send it back through "
                             f"design (D), then move the ticket back to "
                             f"Backlog." if reviewed else
                             f"The design document is still incomplete after "
                             f"{plural(ticket.design_attempts, 'attempt')}:\n"
                             f"{listed}\nFill in these fields (Ticket > Edit "
                             f"design field) or add a note, then move the "
                             f"ticket back to Backlog."), stage=task.stage)
            project.move(ticket, model.BLOCKED, model.AUTHOR_SYSTEM,
                         "design incomplete")
            return
        project.save_ticket(ticket)
        project.log(ticket.id, LOG_EVENT,
                    f"Design needs more work ({reason}); sending it back "
                    f"(attempt {ticket.design_attempts} of {limit})")

    @staticmethod
    def _take_lines(project: Project, ticket: Ticket, text: str) -> str:
        """Keep a YARDARM-RUN: line's command, and the first YARDARM-CHECK:
        line's; the answer without them."""
        rest, command = prompts.parse_run(text)
        if command:
            ticket.run_command = command
            if not ticket.trial_of:
                project.set_run_command(command, ticket.id)
        rest, check = prompts.parse_check(rest)
        if check and ticket.trial_of:
            # Not the project's while it would test the other entrant.
            ticket.trial.setdefault("check", check)
        elif check:
            project.set_check_command(check, ticket.id)
        return rest

    def _verdict(self, project: Project, ticket: Ticket, result: RunResult,
                 who: str = "") -> Tuple[Optional[str], str, str]:
        """A run's verdict, its detail and its summary: from its final
        message (whose YARDARM-RUN: and YARDARM-CHECK: lines are kept), or,
        when that has none, from what it said earlier in the run, which the
        log then says (DB-043)."""
        final = self._take_lines(project, ticket, result.final)
        said = prompts.parse_check(prompts.parse_run(result.said)[0])[0]
        verdict, detail, summary, earlier = prompts.read_verdict(final, said)
        if earlier:
            project.log(ticket.id, LOG_EVENT,
                        f"{who or 'The run'}: no {prompts.RESULT_MARK} line "
                        f"in the final message; took {verdict} from earlier "
                        f"in what it said")
        return verdict, detail, summary

    # -- sea trials (yardarm.trials, DB-060) -----------------------------------
    @staticmethod
    def _on_trial(project: Project, ticket: Ticket) -> bool:
        """Whether the ticket's entrants may be worked on now."""
        return trials.state(ticket) == trials.RUNNING and not ticket.held \
            and ticket.column in model.WORK_COLUMNS \
            and not project.unfinished(ticket)

    def trial_problem(self, project: Project, ticket: Ticket) -> str:
        """Why sea trials cannot start on the ticket; "" when they can."""
        with self.lock:
            if (project.slug, ticket.id) in self.tasks:
                return "a run is going on it"
            return trials.problem(project, ticket, self.settings.git)

    def start_trial(self, project: Project, ticket: Ticket,
                    picks: List[Tuple[str, str]]) -> str:
        """Have two agents, each an (agent, model), build the ticket; why
        not, or ""."""
        with self.lock:
            why = self.trial_problem(project, ticket) or (
                "the two entrants are the same" if len(set(picks)) != 2
                else trials.enter(project, ticket, picks, time.time()))
            if why:
                return why
            project.move(ticket, model.IN_PROCESS, model.AUTHOR_HUMAN,
                         "sea trials: two agents build it")
        self.wake()
        return ""

    @staticmethod
    def may_move(ticket: Ticket, column: str) -> bool:
        """Whether a person may move a ticket whose sea trials have no
        winner: it has no work of its own to review or merge yet, and one
        that waits for the owner's choice has none to carry on with."""
        if trials.state(ticket) == trials.CHOOSE:
            return column in (model.BLOCKED, model.CANCELLED)
        return column not in (model.TESTING, model.REVIEW, model.DONE)

    def _run_trials(self, project: Project) -> None:
        """Settle the trials whose entrants have both finished; the caller
        holds the lock."""
        for ticket in list(project.tickets.values()):
            if not self._on_trial(project, ticket) \
                    or self._ticket_tasks(project, ticket):
                continue
            entrants = trials.sides(project, ticket)
            if any(e.column in model.WORK_COLUMNS for e in entrants):
                continue
            passed = [e for e in entrants if trials.passed(e)]
            for out in entrants:
                if out not in passed:       # so that its changes can be seen
                    branches.commit_ticket(project.worktree_dir(out.id),
                                           f"{out.id}: work in progress")
            if len(passed) > 1:
                order = [e.id for e in passed]
                random.shuffle(order)
                ticket.trial.update(state=trials.JUDGING, order=order,
                                    judge_tries=0)
                project.save_ticket(ticket)
                project.log(ticket.id, LOG_OK, "Sea trials: both passed; a "
                                               "judge compares them next")
            elif passed:
                self._adopt(project, ticket, passed[0],
                            "It passed, and the other did not.")
            else:
                self._owner_chooses(project, ticket,
                                    "Neither entrant passed. Choose the one "
                                    "to carry on with.")

    def _adopt(self, project: Project, ticket: Ticket, entrant: Ticket,
               reason: str, actor: str = model.AUTHOR_SYSTEM) -> str:
        error = trials.adopt(project, ticket, entrant, reason, actor)
        if error:
            project.log(ticket.id, LOG_ERROR, f"Sea trials: {error}")
            if trials.unsettled(ticket):
                self._owner_chooses(project, ticket,
                                    f"{trials.side(entrant)} could not be "
                                    f"made the ticket's work ({error}). "
                                    f"Choose one to try again.")
        return error

    @staticmethod
    def _owner_chooses(project: Project, ticket: Ticket, why: str) -> None:
        ticket.trial.update(state=trials.CHOOSE, reason=why)
        project.comment(ticket, model.AUTHOR_SYSTEM,
                        f"Sea trials: {why} (Ticket > Sea trials)\n\n"
                        + "\n".join(trials.result_line(e) for e in
                                    trials.sides(project, ticket)))
        project.move(ticket, model.BLOCKED, model.AUTHOR_SYSTEM,
                     "sea trials: waiting for you to choose")

    @staticmethod
    def _judged(project: Project, ticket: Ticket) -> List[Ticket]:
        """The entrants in the order the judge sees them."""
        found = [project.entrants.get(str(i))
                 for i in ticket.trial.get("order") or []]
        return [e for e in found if e is not None]

    def _finish_judge(self, project: Project, ticket: Ticket, task: Task,
                      result: RunResult) -> None:
        judged = self._judged(project, ticket)
        answer = prompts.parse_judge(result.final, len(judged)) \
            if result.ok else None
        if answer is None:
            self._close_run(ticket, task.number, "failed")
            reason = result.failure() if not result.ok else \
                "it did not say which is better"
            tries = int(ticket.trial.get("judge_tries") or 0) + 1
            ticket.trial["judge_tries"] = tries
            if tries >= trials.JUDGE_TRIES:
                self._owner_chooses(project, ticket,
                                    f"Both entrants passed, but the judge "
                                    f"gave no answer ({reason}). Choose "
                                    f"one.")
                return
            wait = backoff(tries)
            ticket.retry_after = time.time() + wait
            project.save_ticket(ticket)
            project.log(ticket.id, LOG_ERROR,
                        f"The judge gave no answer: {reason}. Asking again "
                        f"in {int(wait)}s.")
            return
        self._close_run(ticket, task.number, "done")
        better, reasons = answer
        winner = judged[better - 1]
        names = ", ".join(f"solution {n} is {trials.side(e)}"
                          for n, e in enumerate(judged, 1))
        self._adopt(project, ticket, winner,
                    f"Both passed, and the judge ({task.agent}) recommends "
                    f"it: {reasons or 'no reasons given'} (It was not told "
                    f"who built which; {names}.)")

    def choose_entrant(self, project: Project, ticket: Ticket,
                       entrant: Ticket) -> str:
        """The owner takes an entrant's work for the ticket's, in place of
        what it has; why not, or ""."""
        with self.lock:
            if self._ticket_tasks(project, ticket) \
                    or entrant not in trials.choosable(project, ticket):
                return "it cannot be chosen now"
            why = self._adopt(project, ticket, entrant, "You chose it.",
                              model.AUTHOR_HUMAN)
        self.wake()
        return why

    def end_trial(self, project: Project, ticket: Ticket) -> None:
        """The owner calls the trials off: neither is kept, and the ticket
        is built as any other."""
        with self.lock:
            if not trials.unsettled(ticket):
                return
            for task in self._ticket_tasks(project, ticket):
                self._stop_task(task, "the sea trials were called off")
            for entrant in trials.sides(project, ticket):
                entrant.trial["drop"] = True
                project.save_ticket(entrant)
            ticket.trial = {}
            ticket.retry_after = 0.0
            project.save_ticket(ticket)
            project.log(ticket.id, LOG_EVENT, "Sea trials called off by you")
            project.move(ticket, model.BACKLOG, model.AUTHOR_HUMAN,
                         "sea trials called off")
        self.wake()

    def _clear_trials(self, project: Project) -> None:
        """Remove what is left of entrants finished with; the caller holds
        the lock."""
        for entrant in list(project.entrants.values()):
            if (project.slug, entrant.id) not in self.tasks \
                    and trials.finished_with(project, entrant):
                trials.clear(project, entrant)

    def _finish_implement(self, project: Project, ticket: Ticket, task: Task,
                          result: RunResult) -> None:
        verdict, detail, summary = self._verdict(project, ticket, result,
                                                 f"Run {task.number}")
        if verdict == "BLOCKED":
            self._close_run(ticket, task.number, "blocked")
            # The reason first: the board shows a comment's first line.
            project.comment(ticket, model.AUTHOR_AGENT,
                            f"Blocked: {detail or 'no reason given'}"
                            + (f"\n\n{summary}" if summary else ""),
                            stage=task.stage)
            project.move(ticket, model.BLOCKED, model.AUTHOR_SYSTEM,
                         detail or "the agent needs help")
            return
        if verdict == "DONE" and result.exit_code in (0, None) \
                and not result.agent_error:
            self._close_run(ticket, task.number, "done")
            ticket.retry_after = 0.0
            if summary:
                project.comment(ticket, model.AUTHOR_AGENT, summary,
                                stage=task.stage)
            project.move(ticket, model.TESTING, model.AUTHOR_SYSTEM,
                         f"edited by {task.agent}"
                         if task.stage == model.STAGE_EDIT else
                         f"implemented by {task.agent}")
            return
        # No DONE, not even after a clean exit, is a failed run: the agent
        # may have stopped half way.
        self._close_run(ticket, task.number, "failed")
        if not result.ok:
            reason = result.failure()
        elif verdict is None:
            reason = (f"the answer had no {prompts.RESULT_MARK} line, so "
                      f"there is no telling whether the build was finished; "
                      f"{prompts.no_verdict(result.final)}")
        else:
            reason = f"the answer ended {verdict}" \
                + (f": {detail}" if detail else "")
        self._fail(project, ticket, task, reason)

    def _finish_test(self, project: Project, ticket: Ticket, task: Task,
                     result: RunResult) -> Optional[Callable[[], None]]:
        verdict, detail, summary = self._verdict(project, ticket, result,
                                                 f"Run {task.number}")
        if ticket.is_docs and verdict == "PASS":
            folder = os.path.join(task.cwd or project.workspace_dir,
                                  manual.MANUAL_DIR)
            problems = manual.check(folder) + task.manual_problems
            if ticket.title.startswith(manual.COVER_TITLE):
                problems += [p for p in manual.check_cover(folder, True)
                             if p not in problems]
            if problems:
                verdict = "FAIL"
                detail = ("the reviewer passed it, but the manual's check "
                          "does not: " + "; ".join(problems[:12]))
        summary = self._note_changes(project, ticket, task, summary)
        if task.changes is not None and task.changes.outside:
            self._close_run(ticket, task.number, "changed the program")
            self._tester_overstepped(project, ticket, task,
                                     detail if verdict == "FAIL" else "",
                                     summary)
            return None
        if verdict == "PASS" and result.exit_code in (0, None):
            self._close_run(ticket, task.number, "passed")
            if self._checks_failed(project, ticket, task, summary):
                return None
            if self._start_failed(project, ticket, task, summary):
                return None
            return self._test_passed(project, ticket, task, summary)
        if verdict == "FAIL":
            self._close_run(ticket, task.number, "failed tests")
            self._test_failed(project, ticket, task, detail, summary)
            return None
        self._close_run(ticket, task.number, "failed")
        reason = result.failure() if not result.ok else \
            f"the tester gave no PASS or FAIL; {prompts.no_verdict(result.final)}"
        self._fail(project, ticket, task, reason)
        return None

    def _test_passed(self, project: Project, ticket: Ticket, task: Task,
                     summary: str) -> Optional[Callable[[], None]]:
        """The ticket passed testing: commit it and move it to Review, or
        merge it if this was the re-test before merging."""
        ticket.retry_after = 0.0
        if summary:
            project.comment(ticket, model.AUTHOR_AGENT, summary,
                            stage=task.stage)
        message = f"{ticket.id}: {ticket.title}"
        if self.settings.git and task.own_branch:
            note = branches.commit_ticket(task.cwd, message)
            if note:
                project.log(ticket.id, LOG_EVENT, f"git: {note} on "
                            f"{branches.branch_name(ticket.id)}")
            if ticket.land_on_pass:
                column, why = self._land(project, ticket)
                if column != model.TESTING:
                    ticket.land_on_pass = False
                project.move(ticket, column, model.AUTHOR_SYSTEM,
                             why or "passed again on the latest "
                                    "workspace; merged")
                project.save_ticket(ticket)
                return None
        ticket.land_on_pass = False
        if not ticket.is_docs and self.review_on(project):
            # Stays in Testing: the code review comes first.
            ticket.review_pending = True
            project.save_ticket(ticket)
            project.log(ticket.id, LOG_OK,
                        f"Testing passed by {task.agent}; the code review "
                        f"comes next")
        else:
            project.move(ticket, model.REVIEW, model.AUTHOR_SYSTEM,
                         f"passed testing by {task.agent}")
        if not self.settings.git or task.own_branch:
            return None
        directory = project.workspace_dir

        def commit() -> None:
            note = git_commit(directory, message)
            if note:
                project.log(ticket.id, LOG_EVENT, f"git: {note}")
        return commit

    def _test_failed(self, project: Project, ticket: Ticket, task: Task,
                     detail: str, summary: str, heading: str = "Tests failed",
                     author: str = model.AUTHOR_AGENT, why: str = "",
                     kind: str = "test",
                     findings: Optional[List[Dict[str, Any]]] = None) -> None:
        """The ticket failed testing: back to be built, or Blocked after
        too many tries.  ``kind`` and a code review's blocking ``findings``
        are kept on the ticket for the ship's log (DB-058)."""
        ticket.attempts += 1
        landing = ticket.land_on_pass
        ticket.land_on_pass = False
        failure: Dict[str, Any] = {
            "time": time.time(), "kind": kind, "stage": task.stage,
            "run": task.number, "detail": detail[:FAILURE_KEPT]}
        if findings:
            failure["findings"] = [dict(f) for f in findings]
        elif summary:
            failure["summary"] = summary[:FAILURE_KEPT]
        if landing:
            failure["landing"] = True
        ticket.failures.append(failure)
        project.comment(ticket, author,
                        f"{heading}: {detail or 'no detail given'}"
                        + ("\n\nThis was the re-test on top of the "
                           "latest workspace, before merging: the ticket "
                           "passed alone but not with what was merged "
                           "since. Nothing was merged." if landing else "")
                        + (f"\n\n{summary}" if summary else ""),
                        stage=task.stage)
        if ticket.trial_of and len(ticket.failures) >= trials.TRIES:
            project.move(ticket, model.BLOCKED, model.AUTHOR_SYSTEM,
                         f"{FAILED_TESTING} "
                         f"{plural(len(ticket.failures), 'time')}")
            return
        if not ticket.trial_of \
                and ticket.attempts >= self.settings.max_attempts:
            if ticket.fix_rounds < self.settings.fix_rounds:
                self._fix_round(project, ticket, ticket.attempts)
                return
            if self.settings.fix_rounds:
                project.comment(
                    ticket, model.AUTHOR_SYSTEM,
                    f"Still failing after {plural(ticket.fix_rounds, 'round')}"
                    f" of fixing (fix_rounds in the settings): left in "
                    f"Blocked. The last failures:\n\n"
                    + _last_failures(ticket))
            project.move(ticket, model.BLOCKED, model.AUTHOR_SYSTEM,
                         f"{FAILED_TESTING} "
                         f"{plural(ticket.attempts, 'time')}"
                         + (f" after {plural(ticket.fix_rounds, 'round')} "
                            f"of fixing" if ticket.fix_rounds else ""))
            return
        ticket.review_pending = False
        project.move(ticket, model.IN_PROCESS, model.AUTHOR_SYSTEM,
                     why or f"failed testing by {task.agent}")

    def _fix_round(self, project: Project, ticket: Ticket,
                   failed: int) -> None:
        """Send a ticket that failed testing too often back to be fixed:
        the latest failures put in front of the agent, its attempts afresh.
        The caller holds the lock."""
        ticket.fix_rounds += 1
        limit = self.settings.fix_rounds
        project.comment(
            ticket, model.AUTHOR_SYSTEM,
            f"Fix round {ticket.fix_rounds} of {limit}: the tests failed "
            f"{plural(failed, 'time')}. Before anything else, make them "
            f"pass: find what causes each failure below and fix it in the "
            f"code (not by weakening the tests), then check it the way the "
            f"tester will. The latest failures:\n\n" + _last_failures(ticket))
        ticket.attempts = 0
        ticket.retry_after = 0.0
        ticket.review_pending = False
        project.move(ticket, model.IN_PROCESS, model.AUTHOR_SYSTEM,
                     f"fix round {ticket.fix_rounds} of {limit} after "
                     f"{FAILED_TESTING} {plural(failed, 'time')}")

    def _retry_failed_tests(self, project: Project) -> None:
        """Bring back the tickets left in Blocked for failing testing --
        before fix rounds existed, or with rounds since allowed -- for a
        round of fixing.  A ticket in Blocked for any other reason (the
        agent asked for help, it waits for another ticket, its token cap,
        a person put it there) stays.  The caller holds the lock."""
        if not self.settings.fix_rounds:
            return
        for ticket in project.tickets_in(model.BLOCKED):
            if ticket.held or ticket.waiting \
                    or (project.slug, ticket.id) in self.tasks \
                    or ticket.fix_rounds >= self.settings.fix_rounds:
                continue
            last = next((h for h in reversed(ticket.history)
                         if h.get("to") == model.BLOCKED), None)
            if last is None or last.get("actor") != model.AUTHOR_SYSTEM \
                    or not str(last.get("why", "")).startswith(
                        FAILED_TESTING):
                continue
            self._fix_round(project, ticket, max(ticket.attempts, 1))

    def _settle_parts(self, project: Project, ticket: Ticket, task: Task
                      ) -> Optional[Callable[[], None]]:
        """Act on a fanned-out test: it passes only if every tester passes.

        Any tester's FAIL fails the ticket, with every failing tester's
        detail; a tester that broke (no result line, an error) fails the
        run, to be tried again.
        """
        if task.discard:
            for part in task.parts:
                self._close_run(ticket, part.number, "stopped")
            project.save_ticket(ticket)
            project.log(ticket.id, LOG_EVENT, "Runs stopped"
                        + (f": {task.reason}" if task.reason else ""))
            return None
        if any(part.result is not None and part.result.missing
               for part in task.parts):
            for part in task.parts:
                self._close_run(ticket, part.number, "could not start")
            project.save_ticket(ticket)
            self.problem = f"{task.agent} could not start"
            self.problem_until = time.time() + MISSING_BACKOFF
            project.log(ticket.id, LOG_ERROR,
                        f"{task.agent} could not be started. Is it "
                        f"installed and on the PATH? Trying again in "
                        f"{int(MISSING_BACKOFF)}s.")
            return None
        limited = [out_of_tokens(part.result) for part in task.parts
                   if part.result is not None]
        if any(limited):
            for part in task.parts:
                self._close_run(ticket, part.number, "out of tokens"
                                if part.result is not None
                                and out_of_tokens(part.result) else "stopped")
            ticket.retry_after = self._tokens_out(
                project, ticket.id, task.agent,
                next(line for line in limited if line))
            project.save_ticket(ticket)
            return None
        self._tokens_back(task.agent)
        if task.stage == model.STAGE_REVIEW:
            self._settle_review(project, ticket, task)
            return None
        if task.stage == model.STAGE_CHAPTER:
            self._settle_chapters(project, ticket, task)
            return None
        passed: List[Tuple[str, str]] = []
        failed: List[Tuple[str, str, str]] = []
        broken: List[str] = []
        stopped: List[str] = []
        for part in task.parts:
            result = part.result or RunResult(error="the run gave no result")
            verdict, detail, summary = self._verdict(project, ticket, result,
                                                     part.who)
            if result.cancelled:
                stopped.append(part.who)
                outcome = "stopped"
            elif verdict == "PASS" and result.exit_code in (0, None):
                passed.append((part.who, summary))
                outcome = "passed"
            elif verdict == "FAIL":
                failed.append((part.who, detail, summary))
                outcome = "failed tests"
            else:
                reason = result.failure() if not result.ok else \
                    ("the tester gave no PASS or FAIL; "
                     + prompts.no_verdict(result.final))
                broken.append(f"{part.who} (run {part.number}): {reason}")
                outcome = "failed"
            self._close_run(ticket, part.number, outcome)
        if stopped:
            project.save_ticket(ticket)
            project.log(ticket.id, LOG_EVENT,
                        "Testing stopped before every tester finished: "
                        + ", ".join(stopped))
            return None
        notes = self._note_changes(project, ticket, task, "")
        if task.changes is not None and task.changes.outside:
            self._tester_overstepped(
                project, ticket, task,
                "; ".join(f"{who}: {what or 'no detail given'}"
                          for who, what, _ in failed),
                "\n\n".join([f"{who}:\n{text}" for who, _, text in failed
                             if text] + ([notes] if notes else [])))
            return None
        if failed:
            detail = "; ".join(f"{who}: {what or 'no detail given'}"
                               for who, what, _ in failed)
            if broken:
                detail += "; and " + "; ".join(broken)
            summary = "\n\n".join([f"{who}:\n{text}" for who, _, text
                                    in failed if text]
                                   + ([notes] if notes else []))
            self._test_failed(project, ticket, task, detail, summary)
            return None
        if broken:
            self._fail(project, ticket, task, "; ".join(broken))
            return None
        summary = "\n\n".join([f"{who}:\n{text}" if text else
                                f"{who}: passed" for who, text in passed]
                               + ([notes] if notes else []))
        if self._checks_failed(project, ticket, task, summary):
            return None
        if self._start_failed(project, ticket, task, summary):
            return None
        return self._test_passed(project, ticket, task, summary)

    def _finish_outline(self, project: Project, ticket: Ticket, task: Task,
                        result: RunResult) -> None:
        """A whole manual's outline: kept on the ticket and listed in
        book.json, for the chapters' writers."""
        outline = prompts.parse_outline(result.final) if result.ok else None
        directory = task.cwd or project.workspace_dir
        lines = self.program_lines(directory)
        wrong = manualsizes.settle(outline, lines) if outline else ""
        if outline is None or wrong:
            self._close_run(ticket, task.number, "failed")
            reason = result.failure() if not result.ok else wrong or \
                "the answer held no outline (one JSON object with parts " \
                "and chapters)"
            self._fail(project, ticket, task, reason)
            return
        self._close_run(ticket, task.number, "done")
        ticket.outline = outline
        ticket.chapters_done = []
        ticket.retry_after = 0.0
        folder = os.path.join(directory, manual.MANUAL_DIR)
        manual.apply_outline(folder, outline, lines)
        size = manualsizes.of(outline)
        small = manualsizes.small(size)
        shape = f"a {size.name}" + (f" ({outline['form']})"
                                    if outline.get("form") else "")
        chapters = model.outline_chapters(outline)
        project.comment(ticket, model.AUTHOR_AGENT,
                        f"Outline: {plural(len(chapters), 'chapter')}"
                        + ("" if small else
                           f" in {plural(len(outline['parts']), 'part')}")
                        + f". It is to be {shape}.\n\n"
                        + prompts.outline_text(outline), stage=task.stage)
        project.save_ticket(ticket)
        project.log(ticket.id, LOG_OK,
                    f"Outlined by {task.agent} as {shape}: "
                    f"{plural(len(chapters), 'chapter')}, "
                    + ("written in one run" if small else
                       "each to be written by a writer of its own"))
        if size.full and not self._has_cover(project, folder):
            motif = manual.load_motif(project.manual_dir) or manual.MOTIFS[0]
            cover = self._cover_ticket(project, motif)
            # It takes its words, and the check, from the finished book.
            cover.depends_on = [ticket.id]
            project.save_ticket(cover)

    def program_lines(self, directory: str) -> int:
        """How much program there is, to size its manual by."""
        return manualsizes.measure(directory, stop=20_000)

    @staticmethod
    def _has_cover(project: Project, folder: str) -> bool:
        """Whether the manual has a printed cover, or a ticket to draw it."""
        return os.path.exists(os.path.join(folder, "cover.latex")) or any(
            t.is_docs and t.title.startswith(manual.COVER_TITLE)
            and t.column != model.CANCELLED
            for t in project.tickets.values())

    def _settle_chapters(self, project: Project, ticket: Ticket,
                         task: Task) -> None:
        """A round of chapter writers: what each wrote is kept, and only the
        chapters that failed are written again."""
        chapters = model.outline_chapters(ticket.outline)
        written: List[str] = []
        broken: List[str] = []
        stopped: List[str] = []
        blocked: List[str] = []
        for part in task.parts:
            result = part.result or RunResult(error="the run gave no result")
            chapter = chapters[part.share[2][0] - 1]["file"] \
                if part.share[2][0] <= len(chapters) else "?"
            verdict, detail, _ = self._verdict(
                project, ticket, result, f"The writer of {chapter}")
            if result.cancelled:
                stopped.append(chapter)
                outcome = "stopped"
            elif verdict == "DONE" and result.exit_code in (0, None) \
                    and not result.agent_error:
                written.append(chapter)
                outcome = "done"
            elif verdict == "BLOCKED":
                blocked.append(f"{chapter}: {detail or 'no reason given'}")
                outcome = "blocked"
            else:
                reason = result.failure() if not result.ok else \
                    f"the answer had no {prompts.RESULT_MARK} DONE line"
                broken.append(f"{chapter} (run {part.number}): {reason}")
                outcome = "failed"
            self._close_run(ticket, part.number, outcome)
        ticket.chapters_done = list(dict.fromkeys(ticket.chapters_done
                                                  + written))
        left = len(model.chapters_to_write(ticket))
        if written:
            project.log(ticket.id, LOG_OK,
                        f"{plural(len(written), 'chapter')} written: "
                        + ", ".join(written)
                        + (f"; {left} to go" if left else
                           "; the editor is next"))
        if stopped:
            project.save_ticket(ticket)
            project.log(ticket.id, LOG_EVENT, "Writing stopped before every "
                        "writer finished: " + ", ".join(stopped))
            return
        if blocked:
            project.comment(ticket, model.AUTHOR_AGENT,
                            "Blocked: " + "; ".join(blocked),
                            stage=task.stage)
            project.move(ticket, model.BLOCKED, model.AUTHOR_SYSTEM,
                         blocked[0])
            return
        if broken:
            self._fail(project, ticket, task,
                       "; ".join(broken) + " -- only "
                       + ("that chapter is" if len(broken) == 1 else
                          "those chapters are") + " written again")
            return
        ticket.retry_after = 0.0
        project.save_ticket(ticket)

    def _settle_review(self, project: Project, ticket: Ticket,
                       task: Task) -> None:
        """Act on the code review: any blocking finding sends the ticket
        back; otherwise it goes to Review, the other findings kept on it."""
        findings: List[Dict[str, Any]] = []
        summaries: List[str] = []
        broken: List[str] = []
        stopped: List[str] = []
        for part in task.parts:
            result = part.result or RunResult(error="the run gave no result")
            parsed = prompts.parse_review(result.final) \
                if result.ok and not result.cancelled else None
            if result.cancelled:
                stopped.append(part.who)
                outcome = "stopped"
            elif parsed is None:
                reason = result.failure() if not result.ok else \
                    "the reviewer gave no findings as a JSON object"
                broken.append(f"{part.who} (run {part.number}): {reason}")
                outcome = "failed"
            else:
                found, summary = parsed
                focus = prompts.focus_names(part.share[2])
                for item in found:
                    item.update(focus=focus, reviewer=part.share[0])
                findings += found
                if summary:
                    summaries.append(f"{part.who}: {summary}")
                outcome = "changes asked" if any(f["blocking"]
                                                 for f in found) \
                    else "approved"
            self._close_run(ticket, part.number, outcome)
        if stopped:
            project.save_ticket(ticket)
            project.log(ticket.id, LOG_EVENT,
                        "Review stopped before every reviewer finished: "
                        + ", ".join(stopped))
            return
        blocking = [f for f in findings if f["blocking"]]
        if broken and not blocking:
            self._fail(project, ticket, task, "; ".join(broken))
            return
        ticket.findings = [dict(f, time=time.time()) for f in findings]
        listing = "\n".join(_finding_line(f) for f in
                            blocking + [f for f in findings
                                        if not f["blocking"]])
        body = "\n\n".join(part for part in ("\n\n".join(summaries),
                                              listing) if part)
        reviewers = plural(len(task.parts), "reviewer")
        # Where the branch stood, so that the next review sees what the fix
        # changed (DB-042).
        ticket.review_commit = branches.ticket_head(
            project.workspace_dir, ticket.id) \
            if blocking and self.settings.git and task.own_branch else ""
        if blocking:
            first = blocking[0]
            self._test_failed(
                project, ticket, task,
                f"{plural(len(blocking), 'blocking finding')}, the first: "
                f"{_where(first)}{first['problem']}"
                + (f"; and {'; '.join(broken)}" if broken else ""),
                body, heading="Review asked for changes",
                why=f"code review by {task.agent} asked for changes",
                kind="review", findings=blocking)
            return
        ticket.review_pending = False
        ticket.retry_after = 0.0
        project.comment(ticket, model.AUTHOR_AGENT,
                        f"Code review passed ({reviewers}"
                        + (f"; {plural(len(findings), 'finding')} for you, "
                           f"none blocking" if findings else "") + ")."
                        + (f"\n\n{body}" if body else ""),
                        stage=task.stage)
        project.move(ticket, model.REVIEW, model.AUTHOR_SYSTEM,
                     f"passed code review by {task.agent}")

    def _note_changes(self, project: Project, ticket: Ticket, task: Task,
                      summary: str) -> str:
        """Keep what the testers changed on their runs, and add to
        ``summary`` the test files that were there before and changed, so
        that a weakened test is seen."""
        changes = task.changes
        if changes is None:
            return summary
        kept = guard.summary(changes)
        numbers = [p.number for p in task.parts] or [task.number]
        for run in ticket.runs:
            if run.get("n") in numbers and any(kept.values()):
                run["changed"] = kept
        if changes.error:
            project.log(ticket.id, LOG_ERROR,
                        f"The tester's changes could not be checked: "
                        f"{changes.error}")
        if changes.built:
            project.log(ticket.id, LOG_EVENT,
                        f"The tester's build left "
                        f"{plural(len(changes.built), 'file')} outside the "
                        f"tests, not counted as changes: "
                        + guard.Changes.describe(
                            [(path, "A") for path in changes.built], 8)
                        .replace(" (added)", ""))
        if not changes.tests_changed:
            return summary
        note = ("The tester changed test files that were already there; "
                "check that no test was weakened: "
                + guard.Changes.describe(changes.tests_changed) + ".")
        return f"{summary}\n\n{note}" if summary else note

    def _tester_overstepped(self, project: Project, ticket: Ticket,
                            task: Task, failed: str, summary: str) -> None:
        """The testers changed files outside the tests: undone, and the
        ticket back to be built."""
        changes = task.changes
        assert changes is not None
        what = ("yardarm put them back as the build left them"
                if changes.undone else
                f"they could not be put back ({changes.error}), so look at "
                f"the ticket's folder")
        detail = (f"the tester changed files outside the tests, which a "
                  f"tester may not do: "
                  f"{guard.Changes.describe(changes.outside)}; {what}. "
                  f"Building the program to test it is fine, and its build "
                  f"directories, compiled and binary files are not counted; "
                  f"if any of these is something else the build makes, list "
                  f"it in the project's .gitignore and it will not count")
        if failed:
            detail += f". It also reported: {failed}"
        project.log(ticket.id, LOG_ERROR,
                    f"The tester changed {plural(len(changes.outside), 'file')}"
                    f" outside the tests"
                    + ("; undone" if changes.undone else ""))
        self._test_failed(project, ticket, task, detail, summary,
                          heading="Testing failed",
                          author=model.AUTHOR_SYSTEM, kind="tester")

    def _checks_failed(self, project: Project, ticket: Ticket, task: Task,
                       summary: str) -> bool:
        """Record the project's checks, run after the testers passed, and
        send the ticket back if they failed; whether they did."""
        check = task.check
        if check is None:
            return False
        ticket.checks.append({
            "time": time.time(), "command": check.command,
            "exit": check.result.exit_code, "seconds": round(check.seconds, 1),
            "outcome": "passed" if check.ok else "failed",
            "after": "the re-test before merging" if ticket.land_on_pass
            else "testing", "runs": task.label,
            "log": check.log,
        })
        if check.note:
            ticket.checks[-1]["note"] = check.note
        if check.ok:
            project.log(ticket.id, LOG_OK,
                        f"The project's checks passed ({check.command}, "
                        f"{_seconds(check.seconds)}"
                        + (f"; yardarm {check.note}" if check.note else "")
                        + ")")
            return False
        lines = [line for line in check.result.tail.split("\n")
                 if line.strip()][-CHECK_TAIL:]
        output = "\n".join("    " + line for line in lines) \
            or "    (no output)"
        detail = (f"the tester passed it, but the project's checks did not: "
                  f"`{check.command}` {check.ended()}")
        if check.note:
            detail += f" (yardarm {check.note})"
        self._test_failed(
            project, ticket, task, detail,
            f"The last lines of its output ({check.log}):\n\n{output}"
            + (f"\n\nThe tester said:\n{summary}" if summary else ""),
            heading="Checks failed", author=model.AUTHOR_SYSTEM, kind="checks")
        return True

    def _finish_plan(self, task: Task, result: RunResult
                     ) -> Optional[Callable[[], None]]:
        project = task.project
        if task.discard or result.cancelled:
            project.log("plan", LOG_EVENT, "Planning stopped")
            return None
        if result.missing:
            self.problem = f"{task.agent} could not start"
            self.problem_until = time.time() + MISSING_BACKOFF
            project.log("plan", LOG_ERROR, result.error)
            return None
        line = out_of_tokens(result)
        if line:
            self._tokens_out(project, "plan", task.agent, line, again=False)
            return None
        proposals = prompts.parse_plan(result.final)
        if not proposals:
            why = result.failure() if not result.ok else \
                "the answer held no tickets"
            project.log("plan", LOG_ERROR, f"Planning produced nothing: {why}")
            return None
        known = {t.title.strip().lower(): t.id
                 for t in project.tickets.values()}
        made: List[str] = []         # the ticket each proposal is, in order
        added: List[Tuple[Ticket, Dict[str, Any], int]] = []
        for number, item in enumerate(proposals, 1):
            title = item["title"].strip().lower()
            if title in known:
                made.append(known[title])
                continue
            ticket = project.new_ticket(item["title"], item["description"],
                                        item["priority"], actor="planner")
            known[title] = ticket.id
            made.append(ticket.id)
            added.append((ticket, item, number))
        waiting = 0
        for ticket, item, number in added:
            # Only earlier proposals, or tickets already there: what a new
            # ticket waits on can never wait on it in turn.
            needs: List[str] = []
            for ref in item["depends_on"]:
                if isinstance(ref, int):
                    if 1 <= ref < number:
                        needs.append(made[ref - 1])
                elif ref in project.tickets and ref not in \
                        {t.id for t, _, _ in added}:
                    needs.append(ref)
            needs = [d for d in dict.fromkeys(needs) if d != ticket.id]
            if needs:
                ticket.depends_on = needs
                project.save_ticket(ticket)
                waiting += 1
        project.log("plan", LOG_OK,
                    f"Planning added {plural(len(added), 'ticket')} to the "
                    f"Backlog"
                    + (f", {waiting} of them waiting for others"
                       if waiting else "")
                    + ("" if project.state == model.RUNNING else
                       "; start the project to work on them"))
        return None

    def _finish_questions(self, task: Task, result: RunResult
                          ) -> Optional[Callable[[], None]]:
        """The questions before planning: keep them for the owner, or, with
        none worth asking, go on to plan."""
        project = task.project
        tag = model.STAGE_QUESTIONS
        if task.discard or result.cancelled:
            project.log(tag, LOG_EVENT, "Questions stopped; no planning")
            return None
        if result.missing:
            self.problem = f"{task.agent} could not start"
            self.problem_until = time.time() + MISSING_BACKOFF
            project.log(tag, LOG_ERROR, result.error)
            return None
        line = out_of_tokens(result)
        if line:
            self._tokens_out(project, tag, task.agent, line, again=False)
            return None
        questions = prompts.parse_questions(result.final)
        if questions is None:
            why = result.failure() if not result.ok else \
                "the answer held no questions"
            project.log(tag, LOG_ERROR, f"No questions came back ({why}); "
                                        f"planning goes ahead without them")
        elif not questions:
            project.log(tag, LOG_OK, "Nothing to ask about the requirements; "
                                     "planning goes ahead")
        else:
            project.set_questions(questions)
            project.log(tag, LOG_OK,
                        f"{plural(len(questions), 'question')} about the "
                        f"requirements before planning: P on the project "
                        f"answers them")
            return None
        project.clear_questions()
        self._begin(project, None, model.STAGE_PLAN)
        return None

    def _finish_launch(self, task: Task, result: RunResult) -> None:
        project = task.project
        tag = model.STAGE_LAUNCH
        if task.discard or result.cancelled:
            project.log(tag, LOG_EVENT, "Finding how to start it: stopped")
            return
        if result.missing:
            self.problem = f"{task.agent} could not start"
            self.problem_until = time.time() + MISSING_BACKOFF
            project.log(tag, LOG_ERROR, result.error)
            return
        line = out_of_tokens(result)
        if line:
            self._tokens_out(project, tag, task.agent, line, again=False)
            return
        rest, command = prompts.parse_run(result.final)
        if command:
            project.run_merged = command       # it read the workspace
            if not project.set_run_command(command, tag):
                project.save()
                project.log(tag, LOG_OK, f"How to run it: {command} (as "
                                         f"before)")
            return
        if command == "":
            why = rest.strip().split("\n")[-1] if rest.strip() else ""
            project.log(tag, LOG_ERROR, "The agent found nothing to run yet"
                        + (f": {why}" if why else ""))
            return
        why = result.failure() if not result.ok else \
            f"the answer had no {prompts.RUN_MARK} line"
        project.log(tag, LOG_ERROR, f"Could not find how to start it: {why}")
    def _finish_motif(self, task: Task, result: RunResult
                      ) -> Optional[Callable[[], None]]:
        project = task.project
        self._motif_wishes.pop(project.slug, None)
        if task.discard or result.cancelled:
            project.log("motif", LOG_EVENT, "Motif suggestions stopped")
            return None
        if result.missing:
            self.problem = f"{task.agent} could not start"
            self.problem_until = time.time() + MISSING_BACKOFF
            project.log("motif", LOG_ERROR, result.error)
            return None
        line = out_of_tokens(result)
        if line:
            self._tokens_out(project, "motif", task.agent, line, again=False)
            return None
        motifs = manual.parse_motifs(result.final)
        if not motifs:
            why = result.failure() if not result.ok else \
                "the answer held no motifs"
            project.log("motif", LOG_ERROR, f"No motifs suggested: {why}")
            return None
        manual._write_json(project.motifs_file,
                           {"motifs": [m.to_dict() for m in motifs]})
        project.log("motif", LOG_OK,
                    f"{plural(len(motifs), 'motif')} suggested: "
                    + ", ".join(m.name for m in motifs)
                    + ". Manual > Choose motif to use one.")
        return None

    # -- the manual -------------------------------------------------------------
    def has_manual(self, project: Project) -> bool:
        return manual.exists(project.manual_dir)

    def start_manual(self, project: Project, author: str,
                     motif: manual.Motif) -> Ticket:
        """Give the project a manual: its frame in the workspace, and a docs
        ticket to write it."""
        with self.lock:
            manual.create(project.manual_dir, project.name, author, motif)
            self._commit_manual(project, "yardarm: start the manual")
            ticket = project.new_ticket(
                FIRST_EDITION_TITLE,
                "Write the program's manual from its code and "
                "documentation: what it is, how to install and run it, and "
                "everything a user needs to use it. As small as will do "
                "that: a page for a program with one job, a book only for a "
                "large one. Fill in book.json's facts from the project.",
                actor=model.AUTHOR_SYSTEM, kind=model.KIND_DOCS)
            ticket.whole_manual = True
            project.save_ticket(ticket)
            project.log("", LOG_OK, f"Manual started, in the "
                                    f"{motif.name} motif")
        self.wake()
        return ticket

    def refresh_manual(self, project: Project) -> Ticket:
        """A docs ticket to go over the whole manual against the code."""
        with self.lock:
            ticket = project.new_ticket(
                "Manual: check every chapter against the program",
                "Read the program as it is now and go over the whole manual "
                "against it: every command, option, setting, output and "
                "exit status it gives. Settle again how big it should be: "
                "as small as tells a user what they need. "
                "Fix what has drifted, add what is missing, "
                "and take out what the program no longer does.",
                actor=model.AUTHOR_HUMAN, kind=model.KIND_DOCS)
            ticket.whole_manual = True
            project.save_ticket(ticket)
        self.wake()
        return ticket

    def set_motif(self, project: Project, motif: manual.Motif) -> None:
        with self.lock:
            manual.save_motif(project.manual_dir, motif)
            self._commit_manual(project, f"yardarm: the manual's motif is "
                                         f"now {motif.name}")
            project.log("", LOG_OK, f"Manual motif set to {motif.name}")
            book = manual.load_book(project.manual_dir)
            if manualsizes.of(book).full and not manualsizes.pending(book):
                self._cover_ticket(project, motif)
        self.wake()

    def _cover_ticket(self, project: Project, motif: manual.Motif) -> Ticket:
        """A docs ticket to draw the cover in ``motif``: a new one, or the one
        waiting in the Backlog brought up to date.  The caller holds the
        lock."""
        title = f"{manual.COVER_TITLE} in the {motif.name} motif"
        description = (
            f"Draw the paperback's cover (manual/cover.latex) and the front "
            f"cover's art (manual/cover.svg) in the {motif.name} motif: "
            f"{motif.description}")
        waiting = [t for t in project.tickets_in(model.BACKLOG)
                   + [t for t in project.tickets_in(model.BLOCKED)
                      if t.waiting]
                   if t.is_docs and t.title.startswith(manual.COVER_TITLE)
                   and not t.runs]
        if waiting:
            ticket = waiting[0]
            ticket.title, ticket.description = title, description
            project.save_ticket(ticket)
            project.log(ticket.id, LOG_EVENT, f"Cover now to be drawn in the "
                                              f"{motif.name} motif")
            return ticket
        return project.new_ticket(title, description,
                                  actor=model.AUTHOR_SYSTEM,
                                  kind=model.KIND_DOCS)

    def suggest_motifs(self, project: Project, wishes: str = "") -> bool:
        """Start a run that suggests motifs; False when one is going."""
        with self.lock:
            if (project.slug, MOTIF_KEY) in self.tasks:
                return False
            self._motif_wishes[project.slug] = wishes
            self._begin(project, None, model.STAGE_MOTIF)
            return True

    # -- the ship's log ----------------------------------------------------------
    def read_failures(self, project: Project) -> str:
        """Start a run that reads what sent the project's tickets back and
        proposes rules (:mod:`yardarm.shipslog`); "" when started, else why
        not."""
        with self.lock:
            if self.reading_failures(project):
                return "an agent is already reading them"
            if not shipslog.enough(shipslog.gather(
                    project.tickets.values())):
                return (f"a rule needs failures of "
                        f"{shipslog.FEWEST_TICKETS} code tickets or more, "
                        f"and there are not that many")
            self._begin(project, None, model.STAGE_SHIPSLOG)
            return ""

    def reading_failures(self, project: Project) -> bool:
        with self.lock:
            return (project.slug, SHIPSLOG_KEY) in self.tasks

    def _finish_shipslog(self, task: Task, result: RunResult) -> None:
        """Keep the rules proposed, for the owner to decide on."""
        project, tag = task.project, model.STAGE_SHIPSLOG
        if task.discard or result.cancelled:
            project.log(tag, LOG_EVENT, "Reading the failures stopped")
            return
        if result.missing:
            self.problem = f"{task.agent} could not start"
            self.problem_until = time.time() + MISSING_BACKOFF
            project.log(tag, LOG_ERROR, result.error)
            return
        line = out_of_tokens(result)
        if line:
            self._tokens_out(project, tag, task.agent, line, again=False)
            return
        known = shipslog.load(project)
        found = shipslog.propose(result.final, list(project.tickets.values()),
                                 known, time.time()) if result.ok else None
        if found is None:
            why = result.failure() if not result.ok else \
                "the answer held no JSON object with rules"
            project.log(tag, LOG_ERROR, f"No rules proposed: {why}")
            return
        if not found:
            project.log(tag, LOG_OK, "The failures were read: nothing that "
                        "recurs and calls for a new rule")
            return
        shipslog.save(project, known + found)
        project.log(tag, LOG_OK,
                    f"{plural(len(found), 'rule')} proposed from what sent "
                    f"tickets back: View > Ship's log to decide")

    def suggesting(self, project: Project) -> bool:
        with self.lock:
            return (project.slug, MOTIF_KEY) in self.tasks

    @staticmethod
    def suggested_motifs(project: Project) -> List[manual.Motif]:
        data = manual._read_json(project.motifs_file) or {}
        return [manual.Motif.from_dict(m) for m in data.get("motifs") or []
                if isinstance(m, dict)]

    def _commit_manual(self, project: Project, message: str) -> None:
        if not self.settings.git:
            return
        note = branches.commit_workspace(project.workspace_dir, message)
        if note:
            project.log("", LOG_EVENT, f"git: {note}")

    def _follow_up(self, project: Project, merged: Ticket) -> None:
        """After a code ticket is merged, a docs ticket to cover it.

        Merged work collects in one docs ticket while it waits in the
        Backlog, so a run of merges makes one pass over the manual, not
        one each.  The caller holds the lock.
        """
        if not self.has_manual(project):
            return
        files = branches.last_merge_files(project.workspace_dir)
        code = [f for f in files
                if not f.startswith(manual.MANUAL_DIR + "/")]
        if files and not code:
            return
        summary = str(merged.design.get("summary") or merged.description
                      or "").strip()
        meets = str(merged.design.get("user_experience") or "").strip()
        criteria = model.as_items(merged.design.get("acceptance_criteria"))
        lines = [f"## {merged.id}: {merged.title}"]
        if summary:
            lines.append(summary)
        if meets:
            lines.append("How users meet it: " + meets)
        if criteria:
            lines.append("Its acceptance criteria (what a user can see of "
                         "them belongs in the guide, the reference and the "
                         "index):\n" + "\n".join(
                             f"{n}. {c}" for n, c in enumerate(criteria, 1)))
        entry = {"ticket": merged.id, "title": merged.title,
                 "criteria": criteria}
        # A program that has outgrown its manual has it planned again.
        replan = manualsizes.outgrown(
            manual.load_book(project.manual_dir),
            self.program_lines(project.workspace_dir))
        if code:
            shown = ", ".join(code[:25]) + (" ..." if len(code) > 25 else "")
            lines.append(f"Files changed: {shown}")
        section = "\n\n".join(lines)
        waiting = [t for t in project.tickets_in(model.BACKLOG)
                   + [t for t in project.tickets_in(model.BLOCKED)
                      if t.waiting]
                   if t.is_docs and t.title == FOLLOW_UP_TITLE
                   and not t.runs]
        if waiting:
            ticket = waiting[0]
            ticket.description = (ticket.description.rstrip() + "\n\n"
                                  + section)
            ticket.checklist.append(entry)
            ticket.whole_manual = ticket.whole_manual or replan
            project.save_ticket(ticket)
            project.log(ticket.id, LOG_EVENT, f"{merged.id} added to the "
                                              f"manual's follow-up")
            return
        ticket = project.new_ticket(
            FOLLOW_UP_TITLE,
            "Work below has been merged into the program. Bring the "
            "manual up to date with it, wherever it tells users of what "
            "changed, and no longer than it needs to be. Read the code for "
            "the details.\n\n" + section,
            actor=model.AUTHOR_SYSTEM, kind=model.KIND_DOCS)
        ticket.checklist.append(entry)
        ticket.whole_manual = replan
        # Until the first edition is written there is nothing to bring up
        # to date (DB-063).
        ticket.depends_on = [
            t.id for t in project.tickets.values()
            if t.is_docs and t.title == FIRST_EDITION_TITLE
            and t.column not in model.FINISHED_COLUMNS]
        if not ticket.depends_on and not manual.has_chapters(
                manual.load_book(project.manual_dir)):
            ticket.whole_manual = True      # it was cancelled: write it all
        project.save_ticket(ticket)
        project.log(ticket.id, LOG_EVENT, f"Docs follow-up for {merged.id}")

    # -- stopping runs ---------------------------------------------------------
    def _stop_task(self, task: Task, reason: str) -> None:
        if task.discard:
            return
        task.discard = True
        task.reason = reason
        for run in task.agent_runs():
            run.cancel()
        if task.checker is not None:
            task.checker.cancel()
        if task.start_cancel is not None:
            task.start_cancel.set()

    def stop_project_runs(self, project: Project, reason: str) -> int:
        with self.lock:
            tasks = [t for t in self.tasks.values() if t.project is project
                     and not t.discard]
            for task in tasks:
                self._stop_task(task, reason)
            return len(tasks)

    # -- what a person does ----------------------------------------------------
    def start_project(self, project: Project) -> None:
        with self.lock:
            self.alarm = ""
            project.state = model.RUNNING
            project.save()
            work = sum(1 for t in project.tickets.values()
                       if t.column in model.WORK_COLUMNS)
            project.log("", LOG_EVENT, f"Processing started: "
                                       f"{plural(work, 'ticket')} to work on")
        self.wake()

    def pause_project(self, project: Project, stop_running: bool) -> int:
        """Start no new runs; with ``stop_running``, stop those going too."""
        with self.lock:
            project.state = model.PAUSED
            project.save()
            stopped = self.stop_project_runs(project, "paused") \
                if stop_running else 0
            going = len([t for t in self.tasks.values()
                         if t.project is project and not t.discard])
            text = "Processing paused"
            if stopped:
                text += f"; {plural(stopped, 'run')} stopped"
            elif going:
                text += f"; {plural(going, 'run')} will finish"
            project.log("", LOG_EVENT, text)
            return stopped

    def restart_project(self, project: Project) -> None:
        """Stop what is running, re-read the project from disk, and start
        again from the board as it stands.

        Retry counts and back-offs are cleared, so tickets that were waiting
        out a failure get a fresh go; Review, Blocked and Done stay as they
        are -- those wait for a person.
        """
        with self.lock:
            self.stop_project_runs(project, "restarted")
            project.load()
            work = 0
            for ticket in [*project.tickets.values(),
                           *project.entrants.values()]:
                changed = False
                if ticket.active is not None:
                    self._close_open_runs(ticket, "stopped")
                    ticket.active = None
                    changed = True
                if ticket.column in model.WORK_COLUMNS:
                    work += not ticket.trial_of
                    if ticket.attempts or ticket.retry_after \
                            or ticket.design_attempts:
                        ticket.attempts = 0
                        ticket.design_attempts = 0
                        ticket.retry_after = 0.0
                        changed = True
                if changed:
                    project.save_ticket(ticket)
            if self.settings.git and not any(
                    t.project is project for t in self.tasks.values()):
                self._tidy(project)
            project.state = model.RUNNING
            project.save()
            project.log("", LOG_EVENT, f"Restarted from the current state: "
                                       f"{plural(work, 'ticket')} to work on")
        self.wake()

    def plan(self, project: Project, ask: Optional[bool] = None) -> bool:
        """Start planning; False when it is already going.

        With ``ask`` (by default the ``questions`` setting), a questions run
        goes first: its questions wait for the owner (:meth:`answer`), and
        with none worth asking the planning run follows by itself.
        """
        with self.lock:
            if self.planning(project):
                return False
            if ask is None:
                ask = self.settings.questions
            self._begin(project, None, model.STAGE_QUESTIONS if ask
                        else model.STAGE_PLAN)
            return True

    def planning(self, project: Project) -> bool:
        """Whether a planning run, or the questions before it, is going."""
        with self.lock:
            return any((project.slug, key) in self.tasks
                       for key in (PLAN_KEY, QUESTIONS_KEY))

    def answer(self, project: Project,
               answers: List[Tuple[str, str]]) -> bool:
        """The owner's answers to the waiting questions: added to the
        requirements under Decisions (a blank one is left out), and the
        planning run started.  False when planning is already going."""
        with self.lock:
            if self.planning(project):
                return False
            added = project.add_decisions(answers)
            project.clear_questions()
            project.log(model.STAGE_QUESTIONS, LOG_EVENT,
                        f"{plural(added, 'answer')} added to the "
                        f"requirements, under Decisions" if added else
                        "Planning without answering the questions")
            self._begin(project, None, model.STAGE_PLAN)
            return True

    def launch(self, project: Project) -> bool:
        """Ask the agent how the project is started; False when that is
        already being asked."""
        with self.lock:
            if (project.slug, LAUNCH_KEY) in self.tasks:
                return False
            self._begin(project, None, model.STAGE_LAUNCH)
            return True

    def launching(self, project: Project) -> bool:
        with self.lock:
            return (project.slug, LAUNCH_KEY) in self.tasks

    def move_ticket(self, project: Project, ticket: Ticket,
                    column: str) -> None:
        """A person moves a ticket: any column to any column.

        A run on the ticket is stopped and its result thrown away, and the
        ticket's retry counts start over: a person moving it is a fresh
        start.

        Moving a ticket to Done lands it (:meth:`_land`): merged at once if
        it was tested on the workspace as it is, else tested again on top of
        it first.
        """
        with self.lock:
            if trials.unsettled(ticket) and not self.may_move(ticket,
                                                              column):
                project.log(ticket.id, LOG_ERROR,
                            f"Not moved to {model.column_title(column)}: its "
                            f"sea trials have no winner yet")
                return
            for task in self._ticket_tasks(project, ticket):
                self._stop_task(task, f"moved to {model.column_title(column)}")
            for entrant in trials.sides(project, ticket):
                if entrant.retry_after:
                    entrant.retry_after = 0.0
                    project.save_ticket(entrant)
            ticket.attempts = 0
            ticket.design_attempts = 0
            ticket.fix_rounds = 0
            ticket.retry_after = 0.0
            ticket.land_on_pass = False
            ticket.budget_from = project.ticket_usage(ticket).tokens
            ticket.held = False
            ticket.waiting, ticket.wait_from = False, ""
            why = ""
            if column == model.DONE and ticket.column != model.DONE:
                column, why = self._land(project, ticket)
            project.move(ticket, column, model.AUTHOR_HUMAN, why)
        self.wake()

    def hold_ticket(self, project: Project, ticket: Ticket,
                    hold: bool) -> bool:
        """A person holds a ticket, or releases it; True if a run stopped.

        Held, its run is stopped and its result thrown away, as a move
        would, but it stays where it is, and no run starts on it (nor does
        auto-approve land it) until it is released.  The project's other
        tickets carry on.  Released, it is picked up from where it stands.
        """
        with self.lock:
            stopped = False
            if hold:
                for task in self._ticket_tasks(project, ticket):
                    stopped = stopped or not task.discard
                    self._stop_task(task, "held")
            if ticket.held != hold:
                ticket.held = hold
                project.save_ticket(ticket)
                project.log(ticket.id, LOG_EVENT, (
                    "Held by you" + ("; its run was stopped" if stopped
                                     else "")
                    + ": no run starts on it until it is released")
                    if hold else "Released by you: it is worked on again")
        if not hold:
            self.wake()
        return stopped

    def retry_now(self, project: Project, ticket: Ticket) -> str:
        """A person asks for a ticket waiting to be tried again to be tried
        now (DB-048): its wait is cleared, and so is its agent's wait for
        tokens, or for an agent that could not start; what was waiting, or
        '' when nothing was."""
        with self.lock:
            now = time.time()
            waited: List[str] = []
            for each in [e for e in trials.sides(project, ticket)
                         if e.column in model.WORK_COLUMNS] \
                    if self._on_trial(project, ticket) else [ticket]:
                if each.retry_after > now:
                    waited.append(f"its retry in "
                                  f"{int(each.retry_after - now)}s")
                    each.retry_after = 0.0
                    project.save_ticket(each)
                agent = self.runs_with(project, each,
                                       self.stage_for(each))[0]
                if agent in self.tokens_waiting(now):
                    waited.append(f"{agent}'s wait for tokens")
                    self.token_until.pop(agent, None)
            if self.problem_until > now:
                waited.append(f"the wait after \"{self.problem}\"")
                self.problem_until = 0.0
                self.problem = ""
            if waited:
                project.log(ticket.id, LOG_EVENT,
                            "Retry now, asked by you: cleared "
                            + " and ".join(waited))
        self.wake()
        return " and ".join(waited)

    def _land(self, project: Project, ticket: Ticket) -> Tuple[str, str]:
        """Take a ticket a person has passed to Done: (column, why).

        If its branch holds everything the workspace does, what was tested
        is exactly what merging makes, so it is merged and goes to Done.  If
        the workspace has moved on, the branch is brought up to date and the
        ticket goes back to Testing, to be merged the moment it passes
        again.  A conflict, either way, sends it to In Process.  The caller
        holds the lock.
        """
        repo = project.workspace_dir
        if not self.settings.git or not branches.has_branch(repo, ticket.id):
            return model.DONE, ""
        if branches.is_current(repo, ticket.id):
            if self._merge(project, ticket):
                return model.DONE, ""
            return model.IN_PROCESS, "the merge failed"
        base = branches.base_branch(repo)
        done, note = branches.bring_up_to_date(
            repo, project.worktree_dir(ticket.id), ticket.id)
        if not done:
            project.comment(ticket, model.AUTHOR_SYSTEM,
                            f"Could not merge into {base}: it has moved on "
                            f"since this ticket was tested, and bringing the "
                            f"branch up to date failed ({note}). Nothing was "
                            f"merged. Sent back to In Process: the next build "
                            f"merges {base} in and resolves it, and it comes "
                            f"back to Review.", stage=model.STAGE_IMPLEMENT)
            project.log(ticket.id, LOG_ERROR, f"git: {note}")
            return model.IN_PROCESS, f"could not bring it up to date with " \
                                     f"{base}"
        ticket.run_base = project.merged_run
        ticket.land_on_pass = True
        waiting = "" if project.state == model.RUNNING else \
            " Start the project for the re-test to run."
        project.comment(ticket, model.AUTHOR_SYSTEM,
                        f"{base} has moved on since this ticket was tested, "
                        f"so it is tested again on top of it before merging "
                        f"({note}). It is merged and put in Done the moment "
                        f"it passes; if it fails, it goes back to be fixed "
                        f"and nothing is merged.{waiting}",
                        stage=model.STAGE_TEST)
        project.log(ticket.id, LOG_EVENT, f"git: {note}; re-testing before "
                                          f"the merge")
        return model.TESTING, f"re-testing on the latest {base} before " \
                              f"merging"

    def _merge(self, project: Project, ticket: Ticket) -> bool:
        """Merge a finished ticket's branch; whether it may go to Done."""
        repo = project.workspace_dir
        if not self.settings.git or not branches.has_branch(repo, ticket.id):
            return True
        merged, note, kept = branches.merge_ticket(
            repo, project.worktree_dir(ticket.id), ticket.id,
            f"{ticket.id}: {ticket.title}")
        if merged:
            project.merge_run_command(ticket)
            if note:
                project.log(ticket.id, LOG_OK, f"git: {note}")
                if kept:
                    project.comment(
                        ticket, model.AUTHOR_SYSTEM,
                        f"Its worktree still held changes that were never "
                        f"committed, so never tested. They were not merged; "
                        f"they are kept on the branch {kept} in the "
                        f"workspace's repository.")
                    project.log(ticket.id, LOG_ERROR,
                                f"git: uncommitted changes not merged; kept "
                                f"on {kept}")
                if not ticket.is_docs:
                    self._follow_up(project, ticket)
            return True
        project.comment(ticket, model.AUTHOR_SYSTEM,
                        f"Could not merge into "
                        f"{branches.base_branch(repo)}: {note}. Sent back "
                        f"to In Process to bring the branch up to date; it "
                        f"will come back to Review.",
                        stage=model.STAGE_IMPLEMENT)
        project.log(ticket.id, LOG_ERROR, f"git: merge failed: {note}")
        return False

    def edit_ticket(self, project: Project, ticket: Ticket, title: str,
                    description: str, priority: str) -> None:
        with self.lock:
            ticket.title = title.strip() or ticket.title
            ticket.description = description.strip()
            if priority in model.PRIORITIES:
                ticket.priority = priority
            project.save_ticket(ticket)
            project.log(ticket.id, LOG_EVENT, "Ticket edited")
        self.wake()

    def set_design_field(self, project: Project, ticket: Ticket, key: str,
                         value: str) -> List[str]:
        """A person edits one design field; the design's remaining problems."""
        spec = model.FIELD_BY_KEY[key]
        with self.lock:
            if trials.unsettled(ticket):
                return ["its sea trials are going, from the design as it is"]
            ticket.design[key] = model.as_items(value) if spec.kind == "list" \
                else model.as_text(value)
            problems = model.design_problems(ticket.design)
            ticket.design_problems = problems
            ticket.design_status = (model.DESIGN_COMPLETE if not problems
                                    else model.DESIGN_PENDING)
            project.save_ticket(ticket)
            project.log(ticket.id, LOG_EVENT, f"Design field edited: "
                                              f"{spec.title}")
        self.wake()
        return problems

    def redesign(self, project: Project, ticket: Ticket) -> None:
        """Send the ticket back through the design stage."""
        with self.lock:
            if trials.unsettled(ticket):
                return                  # both entrants build from this one
            task = self.tasks.get((project.slug, ticket.id))
            if task is not None:
                self._stop_task(task, "redesign asked for")
            ticket.design_status = model.DESIGN_PENDING
            ticket.design_attempts = 0
            ticket.retry_after = 0.0
            ticket.design_findings = []
            ticket.design_problems = (
                model.design_problems(ticket.design) or
                ["The project owner asked for the design to be revised: "
                 "take their latest notes and comments into account."])
            project.save_ticket(ticket)
            project.log(ticket.id, LOG_EVENT, "Redesign asked for")
        self.wake()

    def set_auto_approve(self, project: Project, on: bool) -> None:
        """Turn the project's auto-approve on or off; on, what is already in
        Review is landed at the next look, if the project is running."""
        with self.lock:
            project.auto_approve = on
            project.save()
            project.log("", LOG_EVENT,
                        "Auto-approve on: tickets that pass testing are "
                        "merged and put in Done without waiting for you"
                        if on else "Auto-approve off: tickets that pass "
                                   "testing wait in Review for you")
        self.wake()

    def set_priority(self, project: Project, ticket: Ticket,
                     priority: str) -> None:
        with self.lock:
            if priority in model.PRIORITIES and priority != ticket.priority:
                ticket.priority = priority
                project.save_ticket(ticket)
                project.log(ticket.id, LOG_EVENT, f"Priority set to "
                                                  f"{priority}")
        self.wake()
