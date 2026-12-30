# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Martin J. Gallagher
"""Projects on disk: one directory each, under one common root.

Everything about a project stays inside its directory::

    <root>/<project>/
        project.json          name, key, state, settings, next ticket number
        requirements.md       what the project is for
        activity.log          the running log: events and the agents' output
        tickets/TA-001.json   one file per ticket, design document and all
        runs/TA-001/          each agent run's prompt, output and final message
        workspace/            the project's code -- where the agent works

The agent is given ``workspace/`` as its working directory, so the tickets
and logs sit beside the code rather than in it, out of the agent's way.

Files are written whole and renamed into place, so a crash leaves either the
old file or the new one, never half of one.  Nothing here locks: the
workspace's ``lock`` is held by whoever changes a project -- the engine's
threads and the screen alike.
"""

from __future__ import annotations

import collections
import errno
import json
import os
import re
import shutil
import subprocess
import threading
from datetime import datetime
from typing import (Any, Deque, Dict, List, NamedTuple, Optional, Set,
                    Tuple)

from . import model
from .model import Ticket
from .util import now, stamp

#: How many lines of the activity log are kept in memory for the screen.
LOG_MEMORY = 4000
#: When the activity log passes this size it is rotated to activity.log.1.
LOG_ROTATE_BYTES = 8 * 1024 * 1024
#: Longest line the activity log keeps from an agent's output.
LOG_LINE_MAX = 600

LOG_EVENT = "event"      # something yardarm did or decided
LOG_AGENT = "agent"      # a line of an agent's output
LOG_ERROR = "error"      # something went wrong
LOG_OK = "ok"            # something went right: a ticket advanced

REQUIREMENTS_TEMPLATE = """\
# {name}

## Purpose
What is this project for, and who is it for?

## Requirements
-

## Constraints
Languages, frameworks, platforms, performance, security.

## Out of scope
"""


#: The conventions file's name, in the workspace: codex reads it by itself.
CONVENTIONS_FILE = "AGENTS.md"
#: What Claude Code reads by itself: it brings in the conventions file.
CLAUDE_FILE = "CLAUDE.md"
CONVENTIONS_TEMPLATE = """\
# {name}: conventions

How this project is built: every agent that works on it reads this file,
and so does anyone new to it. The requirements say *what* the project is
for; this says *how* the work is done. Keep each section short and true:
an agent that settles one of these points (the test command, say) updates
it, and the change shows in its ticket's diff.

## Stack
The language and its version, the main libraries and tools.

## Run
The command that starts the project, from this directory.

## Test and lint
The commands that run the tests, the linter and the type checker, and
must pass before a ticket is done.

## Layout
Where the code, the tests and anything else live.

## Style
Naming, formatting, error handling, comments: what this code does.

## Done means
What must be true before a ticket is finished: tests written and passing,
the checks clean, the README up to date.
"""
#: Where the owner's answers to the questions asked before planning go.
DECISIONS_HEADING = "## Decisions"
DECISIONS_NOTE = ("The owner's answers to questions asked about these "
                  "requirements before planning; each settles what it "
                  "answers.")
CLAUDE_TEMPLATE = """\
# Claude Code

This project's conventions are kept in AGENTS.md, which every agent reads:

@AGENTS.md
"""


class LogLine(NamedTuple):
    when: float
    ticket: str
    kind: str
    text: str


def atomic_write(path: str, text: str) -> None:
    """Write ``text`` to ``path`` so a crash leaves the old or the new file."""
    directory = os.path.dirname(path)
    os.makedirs(directory, exist_ok=True)
    tmp = os.path.join(directory, f".{os.path.basename(path)}.{os.getpid()}"
                                  f".{threading.get_ident()}.tmp")
    with open(tmp, "w", encoding="utf-8") as handle:
        handle.write(text)
    os.replace(tmp, path)


def write_json(path: str, data) -> None:
    atomic_write(path, json.dumps(data, indent=2, ensure_ascii=False) + "\n")


def read_json(path: str) -> Optional[dict]:
    try:
        with open(path, encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _parse_log_line(line: str) -> Optional[LogLine]:
    parts = line.rstrip("\n").split("\t", 3)
    if len(parts) != 4:
        return None
    try:
        when = datetime.strptime(parts[0], "%Y-%m-%d %H:%M:%S").timestamp()
    except ValueError:
        return None
    return LogLine(when, parts[1], parts[2], parts[3])


_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")


def _clean(text: str) -> str:
    """A line fit for the tab-separated log and the screen: tabs become
    spaces, and other control characters -- a bell, a stray escape -- go."""
    return _CONTROL.sub("", text.replace("\t", "    "))


class Project:
    """One project's directory, loaded."""

    def __init__(self, path: str) -> None:
        self.path = os.path.abspath(path)
        self.slug = os.path.basename(self.path)
        self.name = self.slug
        self.key = "DB"
        self.state = model.PAUSED
        self.created = 0.0
        self.next_number = 1
        #: The agent profile this project uses; blank for the default.
        self.agent = ""
        #: How many tickets at once on this project; 0 for the default.
        self.parallel = 0
        #: How many parallel runs one ticket's stage may use; 0 for the
        #: default.
        self.fan_out = 0
        #: An agent for one stage of this project: stage -> profile name.
        self.stage_agents: Dict[str, str] = {}
        #: Tokens used by runs that belong to no ticket: planning, motifs.
        self.other_usage: Dict[str, Any] = {}
        #: How a person starts the project, as the agent last said it: a
        #: shell command run in ``workspace/``.  Blank until an agent says.
        self.run_command = ""
        #: Which run said so: a ticket id, or "launch".
        self.run_from = ""
        #: The one the work merged so far is started with; "" when not
        #: noted (see ``merged_run``).
        self.run_merged = ""
        #: The project owner's own command, which wins over the agent's.
        self.run_override = ""
        #: How the project's own checks are run (tests, linter, type
        #: checker): the first command an agent said, on a YARDARM-CHECK:
        #: line.  yardarm runs it after every tester's PASS.
        self.check_command = ""
        #: Which ticket said so.
        self.check_from = ""
        #: The owner's own check command, which wins over the agent's.
        self.check_override = ""
        #: Whether the project approves its own tickets: one that passes
        #: testing is landed (merged, Done) without waiting in Review.
        self.auto_approve = False
        #: Whether a ticket that passed testing has its code reviewed
        #: before Review: None follows the settings' ``review``.
        self.review: Optional[bool] = None
        #: Whether a code ticket's design is reviewed before it is built:
        #: None follows the settings' ``design_review`` (DB-042).
        self.design_review: Optional[bool] = None
        #: Hidden from the projects screen by its owner.  Nothing else
        #: changes: its files, tickets and state are as they were.
        self.archived = False
        self.tickets: Dict[str, Ticket] = {}
        #: The entrants of tickets' sea trials (yardarm.trials), apart from
        #: the tickets so that nothing takes one for a ticket.
        self.entrants: Dict[str, Ticket] = {}
        self.log_lines: Deque[LogLine] = collections.deque(maxlen=LOG_MEMORY)
        #: Bumped for every line logged, so a view can tell something is new.
        self.log_seq = 0
        self._log_lock = threading.Lock()
        self._log_bytes = 0

    # -- paths ---------------------------------------------------------------
    @property
    def project_file(self) -> str:
        return os.path.join(self.path, "project.json")

    @property
    def requirements_file(self) -> str:
        return os.path.join(self.path, "requirements.md")

    @property
    def tickets_dir(self) -> str:
        return os.path.join(self.path, "tickets")

    @property
    def runs_dir(self) -> str:
        return os.path.join(self.path, "runs")

    @property
    def workspace_dir(self) -> str:
        return os.path.join(self.path, "workspace")

    @property
    def conventions_file(self) -> str:
        """The project's conventions, ``workspace/AGENTS.md``."""
        return os.path.join(self.workspace_dir, CONVENTIONS_FILE)

    def conventions(self, directory: str = "") -> str:
        """The conventions as ``directory`` holds them (a ticket's own
        worktree, where a build may have changed them), else as the
        workspace does; '' when there are none."""
        for folder in (directory, self.workspace_dir):
            if not folder:
                continue
            try:
                with open(os.path.join(folder, CONVENTIONS_FILE),
                          encoding="utf-8") as handle:
                    return handle.read()
            except OSError:
                continue
        return ""

    def set_conventions(self, text: str) -> None:
        os.makedirs(self.workspace_dir, exist_ok=True)
        atomic_write(self.conventions_file,
                     text if text.endswith("\n") or not text else text + "\n")

    def add_conventions(self) -> bool:
        """Give the workspace AGENTS.md from the template, and a CLAUDE.md
        that brings it in, where they are missing; whether AGENTS.md was
        made."""
        os.makedirs(self.workspace_dir, exist_ok=True)
        made = False
        if not os.path.exists(self.conventions_file):
            atomic_write(self.conventions_file,
                         CONVENTIONS_TEMPLATE.format(name=self.name))
            made = True
        claude = os.path.join(self.workspace_dir, CLAUDE_FILE)
        if not os.path.exists(claude):
            atomic_write(claude, CLAUDE_TEMPLATE)
        return made

    @property
    def worktrees_dir(self) -> str:
        return os.path.join(self.path, "worktrees")

    @property
    def manual_dir(self) -> str:
        """The project's manual, as merged so far (:mod:`yardarm.manual`)."""
        return os.path.join(self.workspace_dir, "manual")

    @property
    def questions_file(self) -> str:
        """Questions about the requirements waiting for the owner's answers
        before planning."""
        return os.path.join(self.path, "questions.json")

    def questions(self) -> List[Dict[str, str]]:
        """The questions waiting for answers; [] when there are none."""
        try:
            with open(self.questions_file, encoding="utf-8") as handle:
                data = json.load(handle)
        except (OSError, ValueError):
            return []
        items = data.get("questions") if isinstance(data, dict) else None
        return [{"question": str(q.get("question", "")),
                 "why": str(q.get("why", ""))}
                for q in items or [] if isinstance(q, dict)
                and q.get("question")]

    def questions_asked(self) -> float:
        """When the waiting questions were asked; 0 when none wait."""
        try:
            with open(self.questions_file, encoding="utf-8") as handle:
                return float(json.load(handle).get("asked") or 0)
        except (OSError, ValueError, AttributeError, TypeError):
            return 0.0

    def set_questions(self, questions: List[Dict[str, str]]) -> None:
        atomic_write(self.questions_file, json.dumps(
            {"asked": now(), "questions": questions}, indent=2) + "\n")

    def clear_questions(self) -> None:
        try:
            os.remove(self.questions_file)
        except OSError:
            pass

    def add_decisions(self, answers: List[Tuple[str, str]],
                      day: str = "") -> int:
        """Add the owner's answers to the requirements, under Decisions and
        a heading for ``day`` (today); how many were added."""
        bullets = [f"- **{' '.join(q.split())}** {' '.join(a.split())}"
                   for q, a in answers if a.strip()]
        if not bullets:
            return 0
        day = day or datetime.now().strftime("%Y-%m-%d")
        text = self.requirements.rstrip()
        lines = text.split("\n") if text else []
        start = next((i for i, line in enumerate(lines)
                      if line.strip().lower() == DECISIONS_HEADING.lower()),
                     None)
        if start is None:
            lines += ["", DECISIONS_HEADING, "", DECISIONS_NOTE, "",
                      f"### {day}", *bullets]
        else:
            end = next((i for i in range(start + 1, len(lines))
                        if lines[i].startswith(("# ", "## "))), len(lines))
            at = end
            while at > start + 1 and not lines[at - 1].strip():
                at -= 1
            last = next((lines[i].strip() for i in range(at - 1, start, -1)
                         if lines[i].startswith("### ")), "")
            block = bullets if last == f"### {day}" else \
                ["", f"### {day}", *bullets]
            if at < len(lines) and at == end:
                block = block + [""]
            lines[at:at] = block
        while lines and not lines[0].strip():
            lines.pop(0)
        self.set_requirements("\n".join(lines))
        return len(bullets)

    @property
    def motifs_file(self) -> str:
        """The motifs an agent last suggested for the manual."""
        return os.path.join(self.path, "motifs.json")

    @property
    def builds_dir(self) -> str:
        """Where the manual's built pages go."""
        return os.path.join(self.path, "build")

    def worktree_dir(self, ticket_id: str) -> str:
        """Where a ticket is built and tested, on a branch of its own: for
        one with sea trials behind it, where the entrant chosen was."""
        ticket = self.tickets.get(ticket_id)
        home = str(ticket.trial.get("home") or "") if ticket else ""
        return os.path.join(self.worktrees_dir,
                            home if home in self.entrants else ticket_id)

    @property
    def trials_dir(self) -> str:
        return os.path.join(self.path, "trials")

    @property
    def log_file(self) -> str:
        return os.path.join(self.path, "activity.log")

    def ticket_file(self, ticket_id: str) -> str:
        return os.path.join(self.trials_dir if ticket_id in self.entrants
                            else self.tickets_dir, f"{ticket_id}.json")

    def run_dir(self, owner: str) -> str:
        return os.path.join(self.runs_dir, owner)

    # -- loading and saving --------------------------------------------------
    @classmethod
    def exists_at(cls, path: str) -> bool:
        return os.path.isfile(os.path.join(path, "project.json"))

    def load(self) -> "Project":
        data = read_json(self.project_file) or {}
        self.name = str(data.get("name") or self.slug)
        self.key = str(data.get("key") or model.project_key(self.name))
        state = data.get("state", model.PAUSED)
        self.state = state if state in (model.RUNNING, model.PAUSED) \
            else model.PAUSED
        self.created = float(data.get("created", 0) or 0)
        self.next_number = max(1, int(data.get("next_number", 1) or 1))
        self.agent = str(data.get("agent") or "")
        try:
            self.parallel = max(0, int(data.get("parallel", 0) or 0))
            self.fan_out = max(0, int(data.get("fan_out", 0) or 0))
            usage = data.get("other_usage")
            self.other_usage = usage if isinstance(usage, dict) else {}
        except (TypeError, ValueError):
            self.parallel = 0
            self.fan_out = 0
        agents = data.get("stage_agents")
        self.stage_agents = {str(k): str(v) for k, v in agents.items()
                             if v} if isinstance(agents, dict) else {}
        self.run_command = str(data.get("run_command") or "")
        self.run_from = str(data.get("run_from") or "")
        self.run_merged = str(data.get("run_merged") or "")
        self.run_override = str(data.get("run_override") or "")
        self.check_command = str(data.get("check_command") or "")
        self.check_from = str(data.get("check_from") or "")
        self.check_override = str(data.get("check_override") or "")
        self.auto_approve = data.get("auto_approve") is True
        self.archived = data.get("archived") is True
        review = data.get("review")
        self.review = review if isinstance(review, bool) else None
        review = data.get("design_review")
        self.design_review = review if isinstance(review, bool) else None
        self.load_tickets()
        self._load_log_tail()
        return self

    def load_tickets(self) -> None:
        self.tickets = {}
        try:
            names = sorted(os.listdir(self.tickets_dir))
        except OSError:
            names = []
        for name in names:
            if not name.endswith(".json") or name.startswith("."):
                continue
            data = read_json(os.path.join(self.tickets_dir, name))
            if not data:
                continue
            ticket = Ticket.from_dict(data)
            if not ticket.id:
                ticket.id = name[:-5]
            self.tickets[ticket.id] = ticket
            # A ticket number at or past next_number -- a file copied in by
            # hand -- must not be handed out again.
            self.next_number = max(self.next_number, ticket.number + 1)

        self.entrants = {}
        try:
            names = sorted(os.listdir(self.trials_dir))
        except OSError:
            names = []
        for name in names:
            data = read_json(os.path.join(self.trials_dir, name)) \
                if name.endswith(".json") else None
            entrant = Ticket.from_dict(data) if data else None
            if entrant is not None and entrant.id == name[:-5] \
                    and entrant.trial_of:
                self.entrants[entrant.id] = entrant

    def find(self, ticket_id: str) -> Optional[Ticket]:
        """A ticket, or an entrant of one's sea trials."""
        return self.tickets.get(ticket_id) or self.entrants.get(ticket_id)

    def _load_log_tail(self) -> None:
        # Under the log's own lock: a run's thread may be logging right now.
        with self._log_lock:
            self.log_lines.clear()
            try:
                size = os.path.getsize(self.log_file)
                with open(self.log_file, "rb") as handle:
                    handle.seek(max(0, size - 1024 * 1024))
                    chunk = handle.read().decode("utf-8", "replace")
            except OSError:
                size, chunk = 0, ""
            self._log_bytes = size
            lines = chunk.split("\n")
            if size > 1024 * 1024:
                lines = lines[1:]             # the first may be cut in half
            for line in lines[-LOG_MEMORY:]:
                parsed = _parse_log_line(line)
                if parsed is not None:
                    self.log_lines.append(parsed)
            self.log_seq += 1

    def save(self) -> None:
        write_json(self.project_file, {
            "name": self.name,
            "key": self.key,
            "state": self.state,
            "created": self.created,
            "next_number": self.next_number,
            "agent": self.agent,
            "parallel": self.parallel,
            "fan_out": self.fan_out,
            "stage_agents": dict(self.stage_agents),
            "other_usage": self.other_usage,
            "run_command": self.run_command,
            "run_from": self.run_from,
            "run_merged": self.run_merged,
            "run_override": self.run_override,
            "check_command": self.check_command,
            "check_from": self.check_from,
            "check_override": self.check_override,
            "auto_approve": self.auto_approve,
            "archived": self.archived,
            "review": self.review,
            "design_review": self.design_review,
        })

    def save_ticket(self, ticket: Ticket) -> None:
        ticket.updated = now()
        if ticket.id in self.entrants:
            os.makedirs(self.trials_dir, exist_ok=True)
        write_json(self.ticket_file(ticket.id), ticket.to_dict())

    # -- requirements --------------------------------------------------------
    @property
    def requirements(self) -> str:
        try:
            with open(self.requirements_file, encoding="utf-8") as handle:
                return handle.read()
        except OSError:
            return ""

    def set_requirements(self, text: str) -> None:
        atomic_write(self.requirements_file,
                     text if text.endswith("\n") or not text else text + "\n")

    def requirements_written(self) -> bool:
        """Whether the requirements say more than the template does."""
        text = self.requirements.strip()
        return bool(text) and text != REQUIREMENTS_TEMPLATE.format(
            name=self.name).strip()

    # -- running it ----------------------------------------------------------
    def set_run_command(self, command: str, said_by: str) -> bool:
        """Record how the agent says the project is started; whether that
        changed anything.  The owner's own command, if any, still wins."""
        command = command.strip()
        if not command or command == self.run_command:
            return False
        self.run_merged = self.merged_run       # noted while it is known
        self.run_command = command
        self.run_from = said_by
        self.save()
        note = " (your own command still wins)" if self.run_override else ""
        self.log(said_by if said_by != "launch" else "", LOG_EVENT,
                 f"How to run it: {command}{note}")
        return True

    @property
    def merged_run(self) -> str:
        """How the agent says the work merged so far is started: not a
        command that a ticket still being built gave."""
        if self.run_merged:
            return self.run_merged
        giver = self.tickets.get(self.run_from)
        if giver is not None and giver.column != model.DONE:
            return ""
        return self.run_command

    def merge_run_command(self, ticket: Ticket) -> None:
        """``ticket`` is merged: how it is started is how the merged work
        is.  The caller holds the lock."""
        if not ticket.run_command:
            return
        self.run_merged = ticket.run_command
        if not self.set_run_command(ticket.run_command, ticket.id):
            self.save()

    @property
    def checks(self) -> str:
        """The command that runs the project's checks: the owner's, else the
        agent's; blank for none."""
        return self.check_override or self.check_command

    def set_check_command(self, command: str, said_by: str) -> bool:
        """Keep the first check command an agent gives; whether it was kept.
        Once the owner has set one, or an agent has, it is not replaced."""
        command = command.strip()
        if not command or self.check_command or self.check_override:
            return False
        self.check_command = command
        self.check_from = said_by
        self.save()
        self.log(said_by, LOG_EVENT, f"How to check it: {command}")
        return True

    def set_archived(self, archived: bool) -> None:
        """Hide the project from the projects screen, or show it again."""
        self.archived = archived
        self.save()
        self.log("", LOG_EVENT, "Archived: hidden from the projects screen"
                 if archived else "Unarchived: back on the projects screen")

    def set_check_override(self, command: str) -> None:
        """The owner's own check command; blank hands the choice back."""
        self.check_override = command.strip()
        self.save()
        self.log("", LOG_EVENT,
                 f"Check command set by you: {self.check_override}"
                 if self.check_override else
                 "Check command cleared: the agent's is used"
                 + (f" ({self.check_command})" if self.check_command else
                    ", once one says it"))

    def set_run_override(self, command: str) -> None:
        """The owner's own command; blank hands the choice back."""
        self.run_override = command.strip()
        self.save()
        self.log("", LOG_EVENT,
                 f"Run command set by you: {self.run_override}"
                 if self.run_override else
                 "Run command cleared: the agent's (or a guess) is used")

    # -- the activity log ----------------------------------------------------
    def log(self, ticket: str, kind: str, text: str) -> None:
        """Add to the running log, on disk and in memory.

        Safe from any thread.  A line of several lines is logged as several.
        """
        when = now()
        rows = [_clean(part)[:LOG_LINE_MAX] for part in text.split("\n")]
        rows = [row for row in rows if row.strip()] or [""]
        with self._log_lock:
            out = "".join(f"{stamp(when)}\t{ticket or '-'}\t{kind}\t{row}\n"
                          for row in rows)
            encoded = out.encode("utf-8")
            try:
                if self._log_bytes + len(encoded) > LOG_ROTATE_BYTES:
                    os.replace(self.log_file, self.log_file + ".1")
                    self._log_bytes = 0
            except OSError:
                pass
            try:
                with open(self.log_file, "ab") as handle:
                    handle.write(encoded)
                self._log_bytes += len(encoded)
            except OSError:
                pass
            for row in rows:
                self.log_lines.append(LogLine(when, ticket or "-", kind, row))
            self.log_seq += 1

    def log_snapshot(self) -> List[LogLine]:
        with self._log_lock:
            return list(self.log_lines)

    def last_activity(self) -> float:
        with self._log_lock:
            return self.log_lines[-1].when if self.log_lines else self.created

    # -- tickets -------------------------------------------------------------
    def new_ticket(self, title: str, description: str = "",
                   priority: str = "normal", actor: str = model.AUTHOR_HUMAN,
                   kind: str = model.KIND_CODE) -> Ticket:
        ticket_id = f"{self.key}-{self.next_number:03d}"
        while ticket_id in self.tickets or os.path.exists(
                self.ticket_file(ticket_id)):
            self.next_number += 1
            ticket_id = f"{self.key}-{self.next_number:03d}"
        self.next_number += 1
        when = now()
        ticket = Ticket(id=ticket_id, title=title.strip(),
                        description=description.strip(),
                        priority=priority if priority in model.PRIORITIES
                        else "normal",
                        created=when, updated=when,
                        kind=kind if kind in model.KINDS
                        else model.KIND_CODE)
        if ticket.is_docs:
            ticket.design_status = model.DESIGN_COMPLETE
        ticket.history.append({"time": when, "actor": actor, "from": "",
                               "to": model.BACKLOG, "why": "created"})
        self.tickets[ticket_id] = ticket
        self.save_ticket(ticket)
        self.save()
        self.log(ticket_id, LOG_EVENT, f"Ticket created by {actor}: "
                                       f"{ticket.title}")
        return ticket

    def add_usage(self, usage) -> None:
        """Count a run that belongs to no ticket."""
        from .agent import Usage
        total = Usage.from_dict(self.other_usage) + usage
        self.other_usage = total.to_dict()
        self.save()

    def usage(self):
        """Every token the project's runs used."""
        from .agent import Usage
        total = Usage.from_dict(self.other_usage)
        for ticket in [*self.tickets.values(), *self.entrants.values()]:
            total = total + ticket.usage
        return total

    def ticket_usage(self, ticket: Ticket):
        """Every token spent on a ticket, its sea trials' included."""
        total = ticket.usage
        for entrant in self.entrants.values():
            if entrant.trial_of == ticket.id:
                total = total + entrant.usage
        return total

    def unfinished(self, ticket: Ticket) -> List[str]:
        """The tickets ``ticket`` depends on that are not finished yet: not
        Done, and not cancelled (whose work will never come).  A ticket that
        no longer exists holds nothing up."""
        out = []
        for other_id in ticket.depends_on:
            other = self.tickets.get(other_id)
            if other is not None and other.column not in \
                    model.FINISHED_COLUMNS:
                out.append(other_id)
        return out

    def needs(self, ticket_id: str) -> Set[str]:
        """Every ticket ``ticket_id`` waits on, directly or through others."""
        seen: Set[str] = set()
        todo = [ticket_id]
        while todo:
            ticket = self.tickets.get(todo.pop())
            for other in ticket.depends_on if ticket else []:
                if other not in seen:
                    seen.add(other)
                    todo.append(other)
        return seen

    def tickets_in(self, column: str) -> List[Ticket]:
        """A column's tickets in the order they are worked on: by priority,
        then number."""
        return sorted((t for t in self.tickets.values() if t.column == column),
                      key=Ticket.sort_key)

    def cards_in(self, column: str) -> List[Ticket]:
        """A column's tickets in the order they are shown: by number."""
        return sorted((t for t in self.tickets.values() if t.column == column),
                      key=lambda t: t.number)

    def counts(self) -> Dict[str, int]:
        out = dict.fromkeys(model.ALL_COLUMN_KEYS, 0)
        for ticket in self.tickets.values():
            out[ticket.column] = out.get(ticket.column, 0) + 1
        return out

    def move(self, ticket: Ticket, column: str, actor: str,
             why: str = "") -> None:
        """Put ``ticket`` in ``column``, with a line in its history and the log."""
        if column == ticket.column:
            return
        before = ticket.column
        ticket.column = column
        ticket.review_pending = False          # a review waits in Testing
        ticket.history.append({"time": now(), "actor": actor, "from": before,
                               "to": column, "why": why})
        self.save_ticket(ticket)
        kind = LOG_OK if column in (model.REVIEW, model.DONE, model.TESTING) \
            else LOG_ERROR if column == model.BLOCKED else LOG_EVENT
        text = (f"Moved {model.column_title(before)} -> "
                f"{model.column_title(column)} by {actor}")
        self.log(ticket.id, kind, text + (f": {why}" if why else ""))

    def comment(self, ticket: Ticket, author: str, text: str,
                stage: str = "") -> None:
        entry = {"time": now(), "author": author, "text": text.strip()}
        if stage:
            entry["stage"] = stage
        ticket.comments.append(entry)
        self.save_ticket(ticket)
        if author == model.AUTHOR_HUMAN:
            self.log(ticket.id, LOG_EVENT, "Comment added")

    def note(self, ticket: Ticket, text: str) -> None:
        ticket.notes.append({"time": now(), "text": text.strip()})
        self.save_ticket(ticket)
        self.log(ticket.id, LOG_EVENT, "Note added")


class InstanceLocked(Exception):
    """Another yardarm is already working on this root."""


class Workspace:
    """Every project under one root, and the lock that guards them."""

    LOCK_NAME = ".yardarm.lock"

    def __init__(self, root: str) -> None:
        self.root = os.path.abspath(os.path.expanduser(root))
        self.lock = threading.RLock()
        self.projects: Dict[str, Project] = {}
        self._lock_fd: Optional[int] = None

    def acquire(self) -> None:
        """Claim the root for this process, or raise :class:`InstanceLocked`.

        Two yardarms on one root would both run the same tickets.  The
        claim is an ``flock`` on a file in the root, so it ends with the
        process however that ends.
        """
        import fcntl

        os.makedirs(self.root, exist_ok=True)
        fd = os.open(os.path.join(self.root, self.LOCK_NAME),
                     os.O_CREAT | os.O_RDWR, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            os.close(fd)
            if exc.errno in (errno.EAGAIN, errno.EACCES, errno.EWOULDBLOCK):
                raise InstanceLocked(self.root) from exc
            raise
        os.ftruncate(fd, 0)
        os.write(fd, str(os.getpid()).encode())
        self._lock_fd = fd

    def release(self) -> None:
        if self._lock_fd is not None:
            os.close(self._lock_fd)
            self._lock_fd = None

    def load(self) -> "Workspace":
        os.makedirs(self.root, exist_ok=True)
        found: Dict[str, Project] = {}
        for name in sorted(os.listdir(self.root)):
            path = os.path.join(self.root, name)
            if name.startswith(".") or not Project.exists_at(path):
                continue
            found[name] = Project(path).load()
        self.projects = found
        return self

    def sorted_projects(self) -> List[Project]:
        return sorted(self.projects.values(), key=lambda p: p.name.lower())

    def create_project(self, name: str, key: str = "", requirements: str = "",
                       git: bool = True) -> Project:
        """Make a new, empty project directory and return it, loaded."""
        name = name.strip()
        slug = model.slugify(name)
        path = os.path.join(self.root, slug)
        suffix = 2
        while os.path.exists(path):
            path = os.path.join(self.root, f"{slug}-{suffix}")
            suffix += 1
        project = Project(path)
        project.name = name
        project.key = (key.strip().upper() or model.project_key(name))[:6]
        project.created = now()
        project.state = model.PAUSED
        for directory in (project.tickets_dir, project.runs_dir,
                          project.workspace_dir):
            os.makedirs(directory, exist_ok=True)
        project.set_requirements(requirements or
                                 REQUIREMENTS_TEMPLATE.format(name=name))
        project.add_conventions()
        project.save()
        if git:
            init_git(project.workspace_dir)
        project.log("", LOG_EVENT, f"Project created in {project.path}")
        self.projects[project.slug] = project
        return project


def init_git(directory: str) -> bool:
    """Make ``directory`` a git repository, if git is here; whether it is."""
    if not shutil.which("git"):
        return False
    if os.path.isdir(os.path.join(directory, ".git")):
        return True
    try:
        result = subprocess.run(["git", "init", "-q"], cwd=directory,
                                stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL, timeout=30)
    except (OSError, subprocess.SubprocessError):
        return False
    return result.returncode == 0


def git_commit(directory: str, message: str) -> str:
    """Commit everything in ``directory``; a short note of what happened."""
    if not shutil.which("git") or not os.path.isdir(
            os.path.join(directory, ".git")):
        return ""

    def git(*args: str) -> subprocess.CompletedProcess:
        return subprocess.run(["git", *args], cwd=directory,
                              capture_output=True, text=True, timeout=60)

    try:
        git("add", "-A")
        if not git("status", "--porcelain").stdout.strip():
            return "nothing to commit"
        identity: List[str] = []
        if not git("config", "user.email").stdout.strip():
            identity = ["-c", "user.name=yardarm",
                        "-c", "user.email=yardarm@localhost"]
        result = subprocess.run(["git", *identity, "commit", "-q", "-m",
                                 message], cwd=directory, capture_output=True,
                                text=True, timeout=60)
    except (OSError, subprocess.SubprocessError) as exc:
        return f"git failed: {exc}"
    if result.returncode != 0:
        return "git commit failed: " + (result.stderr.strip()
                                        or result.stdout.strip())[:200]
    head = git("rev-parse", "--short", "HEAD").stdout.strip()
    return f"committed {head}" if head else "committed"
