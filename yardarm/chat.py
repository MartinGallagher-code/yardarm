# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Martin J. Gallagher
"""Side conversations (DB-041): ask about what is on the screen and get an
answer in a chat box, beside the work, which goes on untouched.

What a conversation is about follows the screen:

* **a run** -- the output of one agent run, or of one part of a fanned-out
  one, being watched: the process or sub-process itself;
* **a ticket** -- its own screen, or its activity log;
* **a project** -- its board, files or log;
* **yardarm** -- the projects screen: every project at once.

The answer comes from an agent run with the read-only arguments, so it can
read the project's files but change nothing.  Asked about a run that Claude
Code did, the first question *forks that run's own session*
(``--resume <its session> --fork-session``): the answer comes from a copy
of the agent that has read, done and said everything the run has so far,
and later questions continue the copy.  The run itself is not touched.
Anything else -- another agent, a ticket, a project, yardarm -- is asked
with what the screen shows written into the question.

A conversation is kept on disk beside what it is about (``*.chat.jsonl``),
so it is still there when it is opened again, and its tokens are counted
on the project.  The standard library only.
"""

from __future__ import annotations

import json
import os
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional

from . import model, procs, prompts
from .agent import AgentRun, ClaudeStream, RunResult
from .config import AgentProfile, Settings
from .store import LOG_AGENT, Project, Workspace
from .util import stamp

KIND_RUN = "run"
KIND_TICKET = "ticket"
KIND_PROJECT = "project"
KIND_APP = "app"

WHO_YOU = "you"
WHO_AGENT = "agent"
WHO_YARDARM = "yardarm"

#: How much of a run's output, and of its prompt, goes into a question that
#: cannot fork the run's session.
LOG_CHARS = 16000
PROMPT_CHARS = 5000
#: Earlier turns of the conversation written into such a question.
HISTORY_TURNS = 12

Runner = Callable[..., Any]


@dataclass
class Target:
    """What a conversation is about."""

    kind: str
    #: Shown on the chat box's frame.
    title: str
    #: Where the conversation is kept.
    path: str
    project: Optional[Project] = None
    ticket_id: str = ""
    #: The run's record and its log, for a run.
    run: Dict[str, Any] = field(default_factory=dict)
    log_path: str = ""


def run_target(project: Project, ticket_id: str, log_path: str,
               title: str) -> Target:
    """The run (or part of one) whose log is ``log_path``."""
    rel = os.path.relpath(log_path, project.path)
    ticket = project.tickets.get(ticket_id)
    run = next((r for r in (ticket.runs if ticket else [])
                if r.get("log") == rel), {})
    base = log_path[:-4] if log_path.endswith(".log") else log_path
    return Target(KIND_RUN, title, base + ".chat.jsonl", project, ticket_id,
                  dict(run), log_path)


def ticket_target(project: Project, ticket_id: str) -> Target:
    return Target(KIND_TICKET, f"{ticket_id} {_dot()} {project.name}",
                  os.path.join(project.runs_dir, ticket_id,
                               "ticket.chat.jsonl"), project, ticket_id)


def project_target(project: Project) -> Target:
    return Target(KIND_PROJECT, project.name,
                  os.path.join(project.path, "chat.jsonl"), project)


def app_target(root: str) -> Target:
    return Target(KIND_APP, "yardarm", os.path.join(root, ".chat.jsonl"))


def _dot() -> str:
    from .theme import glyph
    return glyph("dot")


# -- what the screen shows, written out -----------------------------------------
def _tail(path: str, chars: int) -> str:
    """The end of a file, Claude Code's JSON events made readable."""
    try:
        with open(path, "rb") as handle:
            handle.seek(0, os.SEEK_END)
            size = handle.tell()
            handle.seek(max(0, size - chars * 4))
            raw = handle.read().decode("utf-8", "replace")
    except OSError:
        return ""
    stream = ClaudeStream()
    out: List[str] = []
    for line in raw.split("\n"):
        if line.startswith("{"):
            out.extend(stream.lines(line))
        elif line.strip():
            out.append(line)
    text = "\n".join(out)
    return text[-chars:]


def _head(path: str, chars: int) -> str:
    try:
        with open(path, encoding="utf-8", errors="replace") as handle:
            text = handle.read(chars + 1)
    except OSError:
        return ""
    return text if len(text) <= chars else text[:chars] + "\n[...]"


def session_of(log_path: str) -> str:
    """The Claude Code session a run's log started, or ""."""
    try:
        with open(log_path, encoding="utf-8", errors="replace") as handle:
            for _ in range(40):
                line = handle.readline()
                if not line:
                    break
                if '"session_id"' in line and line.startswith("{"):
                    try:
                        return str(json.loads(line).get("session_id") or "")
                    except ValueError:
                        continue
    except OSError:
        pass
    return ""


def directory_of(log_path: str) -> str:
    """The folder a run ran in, as its log's header says, or ""."""
    try:
        with open(log_path, encoding="utf-8", errors="replace") as handle:
            for _ in range(5):
                line = handle.readline()
                if line.startswith("# directory: "):
                    return line[len("# directory: "):].strip()
    except OSError:
        pass
    return ""


def _ticket_text(project: Project, ticket_id: str) -> str:
    ticket = project.tickets.get(ticket_id)
    if ticket is None:
        return f"Ticket {ticket_id} no longer exists."
    lines = [prompts._ticket_header(ticket),
             f"Column: {model.column_title(ticket.column)}"
             + (" (held)" if ticket.held else "")
             + (" (waiting for other tickets)" if ticket.waiting else "")]
    if ticket.design:
        lines.append("Design document:\n" + prompts.render_design(
            ticket.design))
    for part in (prompts._notes(ticket), prompts._discussion(ticket)):
        if part:
            lines.append(part)
    if ticket.history:
        lines.append("History (latest last):\n" + "\n".join(
            f"- [{stamp(h.get('time'))}] {h.get('from')} -> {h.get('to')}"
            f" by {h.get('actor')}: {h.get('why', '')}"
            for h in ticket.history[-15:]))
    if ticket.runs:
        lines.append("Agent runs (latest last):\n" + "\n".join(
            f"- #{r.get('n')} {r.get('stage')} by {r.get('agent')}: "
            f"{r.get('outcome')}" for r in ticket.runs[-12:]))
    return "\n\n".join(lines)


def _activity(project: Project, count: int, agent_lines: bool) -> str:
    rows = [line for line in project.log_snapshot()
            if agent_lines or line.kind != LOG_AGENT][-count:]
    return "\n".join(f"{stamp(line.when)} {line.ticket} {line.text}"
                     for line in rows)


def _board(project: Project) -> str:
    out = [f"Project {project.name} ({project.key}), "
           f"{'running' if project.state == model.RUNNING else 'paused'}"
           + (", auto-approve on" if project.auto_approve else "")]
    for column in model.COLUMN_KEYS:
        tickets = project.tickets_in(column)
        if tickets:
            out.append(f"{model.column_title(column)}: " + "; ".join(
                f"{t.id} {t.title}" + (" (held)" if t.held else "")
                for t in tickets))
    return "\n".join(out)


def context(target: Target, ws: Optional[Workspace] = None,
            live: Optional[set] = None) -> str:
    """What the screen shows about ``target``, written out for a question
    that cannot fork a session.  ``live`` holds (project slug, ticket) of
    the runs going now."""
    live = live or set()
    project = target.project
    if target.kind == KIND_RUN and project is not None:
        run = target.run
        going = (project.slug, target.ticket_id) in live \
            and run.get("outcome") == "running"
        part = (f", part {run.get('part')} of {run.get('parts')}"
                f" (criteria {run.get('criteria')})" if run.get("parts")
                else "")
        base = target.log_path[:-4] if target.log_path.endswith(".log") \
            else target.log_path
        out = [f"The process: run #{run.get('n', '?')} of ticket "
               f"{target.ticket_id}, stage {run.get('stage', '?')}, agent "
               f"{run.get('agent', '?')}{part}; "
               + ("still running." if going else
                  f"ended: {run.get('outcome', 'unknown')}."),
               "The ticket:\n" + _ticket_text(project, target.ticket_id)]
        prompt = _head(base + ".prompt.md", PROMPT_CHARS)
        if prompt:
            out.append("The task the run was given (its prompt):\n" + prompt)
        log = _tail(target.log_path, LOG_CHARS)
        out.append("The run's output so far (the end of it):\n"
                   + (log or "(nothing yet)"))
        result = _head(base + ".result.md", 4000)
        if result:
            out.append("Its final message:\n" + result)
        return "\n\n".join(out)
    if target.kind == KIND_TICKET and project is not None:
        out = [_ticket_text(project, target.ticket_id)]
        ticket = project.tickets.get(target.ticket_id)
        if ticket and ticket.runs and ticket.runs[-1].get("log"):
            log = _tail(os.path.join(project.path, ticket.runs[-1]["log"]),
                        6000)
            if log:
                out.append("The latest run's output (the end of it):\n" + log)
        return "\n\n".join(out)
    if target.kind == KIND_PROJECT and project is not None:
        req = project.requirements.strip()
        return "\n\n".join([
            "Requirements:\n" + (req[:4000] if req else "(none yet)"),
            "The board:\n" + _board(project),
            "Recent activity (latest last):\n" + _activity(project, 60,
                                                           True)])
    out = []
    projects = list(ws.projects.values()) if ws is not None else []
    for p in projects:
        going = sum(1 for slug, _ in live if slug == p.slug)
        out.append(_board(p) + f"\nAgent runs going: {going}"
                   + "\nRecent events:\n" + _activity(p, 15, False))
    return ("Every project yardarm has:\n\n" + "\n\n".join(out)) if out \
        else "yardarm has no projects yet."


def prompt_for(target: Target, about: str, history: List[Dict[str, Any]],
               question: str) -> str:
    """A question that cannot fork a session: who is asking, what about,
    the conversation so far, the question."""
    subject = {KIND_RUN: "an agent run (a process) yardarm is managing",
               KIND_TICKET: "a ticket on a yardarm board",
               KIND_PROJECT: "a yardarm project",
               KIND_APP: "yardarm, a board that runs coding agents on "
                         "projects' tickets"}[target.kind]
    turns = [m for m in history if m.get("who") in (WHO_YOU, WHO_AGENT)]
    earlier = "\n\n".join(
        f"{'Owner' if m['who'] == WHO_YOU else 'You'}: {m.get('text', '')}"
        for m in turns[-HISTORY_TURNS:])
    return prompts._join(
        f"The project owner is asking you a question about {subject}, in a "
        "side conversation beside the work. Answer from what is below and "
        "from reading the files in your working directory. You are "
        "read-only: change nothing, and do not take up the work yourself. "
        "Answer in plain text, briefly and directly; say so when the "
        "answer is not in what you can see.",
        f"## What the question is about\n{about}",
        f"## The conversation so far\n{earlier}" if earlier else "",
        f"## The question\n{question}")


def fork_framing(question: str) -> str:
    """A question to a forked copy of the run's own session."""
    return ("[A side question from the project owner, asked in yardarm "
            "while your run goes on (or after it ended). You are a copy of "
            "that run: answer from what you have read, done and found, "
            "briefly and in plain text. Do not change any files and do not "
            "carry on with the task in this reply.]\n\n" + question)


def _session_in(path: str) -> str:
    """The session id a Claude Code run's log ends with, or ""."""
    found = ""
    try:
        with open(path, encoding="utf-8", errors="replace") as handle:
            for line in handle:
                if '"session_id"' in line and line.startswith("{"):
                    try:
                        found = str(json.loads(line).get("session_id")
                                    or found)
                    except ValueError:
                        continue
    except OSError:
        pass
    return found


# -- a conversation --------------------------------------------------------------
class Conversation:
    """One side conversation: its messages, kept on disk, and the question
    being answered, on a thread of its own."""

    def __init__(self, target: Target, settings: Settings, root: str,
                 profile: AgentProfile, cwd: str,
                 about: Callable[[], str] = lambda: "",
                 runner: Runner = AgentRun) -> None:
        self.target = target
        self.settings = settings
        self.root = root
        self.profile = profile
        self.cwd = cwd
        self.about = about
        self.runner = runner
        self.messages: List[Dict[str, Any]] = []
        #: The forked session that later questions continue, for a run.
        self.session = ""
        self._lock = threading.Lock()
        self._thread: Optional[threading.Thread] = None
        self._run: Any = None
        self.load()

    # -- on disk ---------------------------------------------------------
    def load(self) -> None:
        try:
            with open(self.target.path, encoding="utf-8") as handle:
                for line in handle:
                    try:
                        entry = json.loads(line)
                    except ValueError:
                        continue
                    if not isinstance(entry, dict):
                        continue
                    if entry.get("session"):
                        self.session = str(entry["session"])
                    if entry.get("who"):
                        self.messages.append(entry)
        except OSError:
            pass

    def _keep(self, entry: Dict[str, Any]) -> None:
        with self._lock:
            if entry.get("who"):
                self.messages.append(entry)
        try:
            os.makedirs(os.path.dirname(self.target.path), exist_ok=True)
            with open(self.target.path, "a", encoding="utf-8") as handle:
                handle.write(json.dumps(entry) + "\n")
        except OSError:
            pass

    # -- asking ----------------------------------------------------------
    @property
    def busy(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def snapshot(self) -> List[Dict[str, Any]]:
        with self._lock:
            return list(self.messages)

    def ask(self, question: str) -> bool:
        """Start answering ``question``; False when one is still being
        answered or it is empty."""
        question = question.strip()
        if not question or self.busy:
            return False
        history = self.snapshot()
        self._keep({"who": WHO_YOU, "text": question, "time": time.time()})
        self._thread = threading.Thread(target=self._answer,
                                        args=(question, history),
                                        daemon=True, name="yardarm-chat")
        self._thread.start()
        return True

    def stop(self) -> None:
        run = self._run
        if run is not None:
            try:
                run.cancel()
            except Exception:                    # never fail the screen
                pass

    def wait(self, timeout: float = 30.0) -> None:
        if self._thread is not None:
            self._thread.join(timeout)

    def _fork_from(self) -> str:
        """The session a question to a Claude Code run continues: the copy
        made already, else the run's own to copy; "" when it cannot."""
        if self.target.kind != KIND_RUN \
                or self.profile.output != "claude-stream-json":
            return ""
        return self.session or session_of(self.target.log_path)

    def _answer(self, question: str, history: List[Dict[str, Any]]) -> None:
        n = sum(1 for m in history if m.get("who") == WHO_YOU) + 1
        base = self.target.path[:-len(".jsonl")] + f"-{n:02d}"
        resume = self._fork_from()
        cwd = self.cwd
        if resume:
            where = directory_of(self.target.log_path)
            if where and os.path.isdir(where):
                cwd = where
            else:
                resume = ""                    # its folder is gone
        argv = self.profile.argv(False, {
            "last_message": base + ".result.md", "workspace": cwd,
            "project": self.target.project.path if self.target.project
            else self.root,
            "ticket": self.target.ticket_id, "stage": "chat"},
            self.profile.models.get("", ""))
        if resume:
            argv += ["--resume", resume]
            if not self.session:
                argv.append("--fork-session")
            text = fork_framing(question)
        else:
            text = prompt_for(self.target, self.about(), history, question)
        slug = self.target.project.slug if self.target.project else "yardarm"
        try:
            run = self.runner(
                argv, cwd, text, base + ".log", final_path=base + ".result.md",
                timeout=self.settings.timeout_minutes * 60,
                output=self.profile.output,
                tag=procs.run_tag(self.root, slug), nice=self.settings.nice,
                max_processes=self.settings.max_processes,
                key_file=self.profile.key_file, key_env=self.profile.key_env)
            self._run = run
            result: RunResult = run.run()
        except Exception as exc:                 # the runner itself broke
            result = RunResult(error=f"{exc!r}")
        finally:
            self._run = None
        if (result.usage.tokens or result.usage.usd) \
                and self.target.project is not None:
            try:
                self.target.project.add_usage(result.usage)
            except Exception:
                pass
        answer = (result.final or "").strip()
        if resume and not self.session:
            forked = _session_in(base + ".log")
            if forked and forked != resume:
                self.session = forked
                self._keep({"session": forked, "time": time.time()})
        if answer and not result.cancelled:
            self._keep({"who": WHO_AGENT, "text": answer, "time": time.time(),
                        "agent": self.profile.name})
            return
        why = ("stopped" if result.cancelled else
               "timed out" if result.timed_out else
               result.error or (f"the agent ended with exit code "
                                f"{result.exit_code} and no answer"
                                if result.exit_code else "no answer came"))
        self._keep({"who": WHO_YARDARM, "text": f"No answer: {why}.",
                    "time": time.time()})
