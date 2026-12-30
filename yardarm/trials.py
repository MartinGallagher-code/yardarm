# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Martin J. Gallagher
"""Sea trials: two agents build one ticket, and the best is kept (DB-060).

Each entrant is a :class:`Ticket` of its own, kept in the project's
``entrants`` (``trials/<id>.json``) and not among its tickets, so nothing
that lists or counts tickets sees it.  It has its own branch and worktree,
both from one commit, and goes through the engine's usual build, testing,
checks and code review.  ``Ticket.trial`` says what a ticket has to do with
trials:

* on the ticket: ``state`` (below), ``entrants`` (their ids), ``winner``,
  ``reason``, ``home`` (whose worktree the ticket uses since), and while the
  judge is at it ``order`` and ``judge_tries``;
* on an entrant: ``of`` (the ticket's id), ``side`` (its letter), ``agent``,
  ``model``, ``check`` (a check command it gave), ``drop`` (not wanted any
  more) and ``gone`` (its branch and worktree are removed).

An entrant that passes is in Review, one that is out in Blocked.  The one
chosen hands the ticket its branch (:func:`adopt`), so that merging, sending
back and re-testing work as for any ticket.  The other keeps its own until
the ticket is Done or cancelled, and can be chosen instead until then.
"""

from __future__ import annotations

import dataclasses
import os
import string
from typing import List, Optional, Tuple

from . import branches, model
from .model import Ticket
from .store import LOG_ERROR, LOG_EVENT, Project
from .util import plural, tokens

RUNNING = "running"            # the entrants are at work
JUDGING = "judging"            # both passed: the judge compares them
CHOOSE = "choose"              # the owner must choose
SETTLED = "settled"            # one was chosen

#: How often an entrant may fail testing before it is out: its first build,
#: and one round of fixing.
TRIES = 2
#: How often the judge is asked before the owner chooses instead.
JUDGE_TRIES = 2


def state(ticket: Ticket) -> str:
    return str(ticket.trial.get("state") or "")


def unsettled(ticket: Ticket) -> bool:
    """Whether the ticket has a trial with no winner yet."""
    return state(ticket) in (RUNNING, JUDGING, CHOOSE)


def every(project: Project, ticket: Ticket) -> List[Ticket]:
    """Every entrant the ticket ever had, those of ended trials too."""
    return sorted((e for e in project.entrants.values()
                   if e.trial_of == ticket.id), key=lambda e: e.id)


def sides(project: Project, ticket: Ticket) -> List[Ticket]:
    """The entrants of the ticket's trial."""
    wanted = ticket.trial.get("entrants")
    return [e for e in every(project, ticket)
            if isinstance(wanted, list) and e.id in wanted]


def side(entrant: Ticket) -> str:
    return str(entrant.trial.get("side") or "?")


def who(entrant: Ticket) -> str:
    """The entrant's agent and model: "claude on opus"."""
    name = str(entrant.trial.get("agent") or "?")
    chosen = entrant.trial.get("model")
    return f"{name} on {chosen}" if chosen else name


def passed(entrant: Ticket) -> bool:
    return entrant.column == model.REVIEW


def gone(entrant: Ticket) -> bool:
    return bool(entrant.trial.get("gone"))


def standing(entrant: Ticket) -> str:
    """How the entrant is doing, in a few words."""
    if passed(entrant):
        text = "passed"
    elif entrant.column == model.BLOCKED:
        why = next((str(h.get("why") or "") for h in
                    reversed(entrant.history)
                    if h.get("to") == model.BLOCKED), "")
        text = "out" + (f": {why}" if why else "")
    elif entrant.column == model.TESTING:
        text = "waiting for its code review" if entrant.review_pending \
            else "in testing"
    else:
        text = "being fixed" if entrant.failures else "being built"
    if entrant.failures and entrant.column != model.BLOCKED:
        text += f", sent back {plural(len(entrant.failures), 'time')}"
    return text


def as_shown(project: Project, entrant: Ticket) -> Ticket:
    """The ticket as an entrant's prompts show it: under the ticket's own
    id, with the entrant's own discussion and findings, and nothing of the
    other entrant or of there being a trial."""
    ticket = project.tickets.get(entrant.trial_of)
    if ticket is None:
        return entrant
    return dataclasses.replace(
        ticket, column=entrant.column, attempts=entrant.attempts,
        comments=ticket.comments + entrant.comments,
        findings=entrant.findings, checks=entrant.checks,
        failures=entrant.failures, review_commit=entrant.review_commit,
        review_pending=entrant.review_pending, trial={})


# ---------------------------------------------------------------------------
# Starting one
# ---------------------------------------------------------------------------

def problem(project: Project, ticket: Ticket, git: bool) -> str:
    """Why sea trials cannot start on the ticket; "" when they can."""
    if ticket.is_docs:
        return "sea trials are for code tickets, and this one is the manual's"
    if not git:
        return ("git is off (git = no in the settings), and each entrant "
                "needs a branch of its own")
    if not branches.available(project.workspace_dir):
        return ("the project's workspace is not a git repository, and each "
                "entrant needs a branch of its own")
    if unsettled(ticket):
        return "its sea trials are already going"
    if ticket.column not in (model.BACKLOG, model.IN_PROCESS, model.BLOCKED):
        return f"it is in {model.column_title(ticket.column)}"
    if not ticket.design_complete:
        return ("its design is not complete yet: both entrants build from "
                "the same design")
    waits = project.unfinished(ticket)
    if waits:
        return f"it waits for {', '.join(waits)}"
    if branches.has_branch(project.workspace_dir, ticket.id):
        return ("it has been built already, and entrants start from "
                "nothing")
    return ""


def enter(project: Project, ticket: Ticket,
          picks: List[Tuple[str, str]], when: float) -> str:
    """Make the entrants, each an (agent, model), from one commit; why not,
    or ''.  Nothing is left behind when it cannot be done."""
    taken = {side(e) for e in every(project, ticket)}
    letters = [c for c in string.ascii_uppercase if c not in taken]
    if len(letters) < len(picks):
        return "it has had too many sea trials"
    made: List[Ticket] = []
    start = ""
    for letter, (agent, chosen) in zip(letters, picks):
        entrant = Ticket(
            id=f"{ticket.id}-{letter}", title=ticket.title,
            description=ticket.description, priority=ticket.priority,
            column=model.IN_PROCESS, created=when, updated=when,
            design=dict(ticket.design), design_status=model.DESIGN_COMPLETE,
            complexity=ticket.complexity,
            complexity_owner=ticket.complexity_owner,
            run_base=project.merged_run,
            trial={"of": ticket.id, "side": letter, "agent": agent,
                   "model": chosen})
        path, note = branches.open_worktree(
            project.workspace_dir, project.worktree_dir(entrant.id),
            entrant.id, sync=False, start=start)
        made.append(entrant)
        if not path:
            for each in made:
                branches.discard(project.workspace_dir,
                                 project.worktree_dir(each.id), each.id)
            return note
        start = start or branches.ticket_head(project.workspace_dir,
                                              entrant.id)
    for entrant in made:
        project.entrants[entrant.id] = entrant
        project.save_ticket(entrant)
    ticket.trial = {"state": RUNNING, "started": when, "base": start,
                    "entrants": [e.id for e in made]}
    ticket.attempts, ticket.fix_rounds = 0, 0
    ticket.retry_after = 0.0
    project.save_ticket(ticket)
    project.log(ticket.id, LOG_EVENT, "Sea trials started: " + "; ".join(
        f"{side(e)} is {who(e)}" for e in made))
    return ""


# ---------------------------------------------------------------------------
# Choosing
# ---------------------------------------------------------------------------

def _hand_over(project: Project, ticket: Ticket, entrant: Ticket) -> str:
    """Give the ticket the entrant's branch, the one it has going back to
    the entrant it came from; an error, or ''."""
    repo = project.workspace_dir
    before = str(ticket.trial.get("winner") or "")
    if before:
        error = branches.rename(repo, ticket.id, before)
        if error:
            return error
    error = branches.rename(repo, entrant.id, ticket.id)
    if error and before:
        branches.rename(repo, before, ticket.id)
    return error


def adopt(project: Project, ticket: Ticket, entrant: Ticket, reason: str,
          actor: str = model.AUTHOR_SYSTEM) -> str:
    """The entrant's work becomes the ticket's: to Review if it passed,
    else back to be built on; an error, or ''."""
    error = _hand_over(project, ticket, entrant)
    if error:
        return error
    ticket.trial.update(state=SETTLED, winner=entrant.id, home=entrant.id,
                        reason=reason)
    mark = {"entrant": entrant.id}
    for name in ("comments", "failures", "checks"):
        own = [item for item in getattr(ticket, name)
               if not item.get("entrant")]
        setattr(ticket, name, own + [dict(item, **mark)
                                     for item in getattr(entrant, name)])
    ticket.findings = [dict(f) for f in entrant.findings]
    ticket.review_commit = entrant.review_commit
    ticket.run_base = entrant.run_base
    if entrant.run_command:
        ticket.run_command = entrant.run_command
        project.set_run_command(entrant.run_command, ticket.id)
    check = str(entrant.trial.get("check") or "")
    if check:
        project.set_check_command(check, ticket.id)
    ticket.attempts, ticket.fix_rounds = 0, 0
    ticket.retry_after = 0.0
    ticket.land_on_pass = False
    ticket.waiting, ticket.wait_from = False, ""
    project.save_ticket(ticket)
    project.comment(ticket, model.AUTHOR_SYSTEM,
                    f"Sea trials: {side(entrant)} ({who(entrant)}) is the "
                    f"ticket's work now. {reason}")
    project.move(ticket, model.REVIEW if passed(entrant)
                 else model.IN_PROCESS, actor,
                 f"sea trials: carrying on with {side(entrant)}")
    return ""


def choosable(project: Project, ticket: Ticket) -> List[Ticket]:
    """The entrants the owner may choose now."""
    if state(ticket) != CHOOSE and not (
            state(ticket) == SETTLED
            and ticket.column in (model.REVIEW, model.BLOCKED)):
        return []
    return [e for e in sides(project, ticket) if not gone(e)
            and e.id != ticket.trial.get("winner")]


def mend(project: Project, ticket: Ticket) -> None:
    """Put the branches back as the ticket's file says they are, after a
    stop in the middle of handing one over."""
    repo = project.workspace_dir
    there = [e for e in sides(project, ticket) if not gone(e)]
    if not there or not branches.available(repo):
        return
    winner = str(ticket.trial.get("winner") or "")
    for entrant in there:
        if entrant.id != winner \
                and not branches.has_branch(repo, entrant.id) \
                and branches.has_branch(repo, ticket.id) \
                and (not winner or branches.has_branch(repo, winner)):
            branches.rename(repo, ticket.id, entrant.id)
    if winner and branches.has_branch(repo, winner) \
            and not branches.has_branch(repo, ticket.id):
        branches.rename(repo, winner, ticket.id)


def finished_with(project: Project, entrant: Ticket) -> bool:
    """Whether the entrant's branch and worktree are not needed again."""
    if gone(entrant):
        return False
    ticket = project.tickets.get(entrant.trial_of)
    if entrant.trial.get("drop"):
        return True
    if ticket is None:
        return False                       # its file is missing: touch nothing
    return ticket.column == model.DONE or (
        ticket.column == model.CANCELLED and state(ticket) == SETTLED
        and ticket.trial.get("winner") != entrant.id)


def clear(project: Project, entrant: Ticket) -> None:
    """Remove the branch and worktree of an entrant that is finished with;
    its record is kept, for the scorecard and the tokens."""
    ticket = project.tickets.get(entrant.trial_of)
    entrant.trial["gone"] = True
    if ticket is not None and ticket.trial.get("winner") == entrant.id:
        # Its branch was the ticket's, merged with it.
        ticket.trial["home"] = ""
        project.save_ticket(ticket)
        project.save_ticket(entrant)
        return
    note, error = branches.discard(project.workspace_dir,
                                   project.worktree_dir(entrant.id),
                                   entrant.id)
    project.save_ticket(entrant)
    if error:
        project.log(entrant.trial_of, LOG_ERROR,
                    f"Sea trials: could not remove {side(entrant)}'s work, "
                    f"so it is left as it is: {error}")
    elif note:
        project.log(entrant.trial_of, LOG_EVENT,
                    f"Sea trials: {side(entrant)} ({who(entrant)}) was not "
                    f"kept; {note}")


# ---------------------------------------------------------------------------
# What the owner is shown
# ---------------------------------------------------------------------------

def result_line(entrant: Ticket) -> str:
    """One entrant's result: "A, claude on opus: passed; 2 builds; 40k
    tokens"."""
    builds = sum(1 for run in entrant.runs
                 if run.get("stage") == model.STAGE_IMPLEMENT)
    notes = len([f for f in entrant.findings if not f.get("blocking")])
    used = entrant.usage.tokens
    return (f"{side(entrant)}, {who(entrant)}: {standing(entrant)}; "
            f"{plural(builds, 'build')}"
            + (f"; {plural(notes, 'review note')}" if notes else "")
            + (f"; {tokens(used)} tokens" if used else ""))


def summary(project: Project, ticket: Ticket) -> str:
    """Where the ticket's sea trials stand, in a sentence."""
    now = state(ticket)
    if now == RUNNING:
        return "Two agents are building this ticket, each on its own."
    if now == JUDGING:
        return "Both passed: a judge compares them next."
    if now == CHOOSE:
        return str(ticket.trial.get("reason") or "Choose one to carry on "
                                                 "with.")
    winner = project.entrants.get(str(ticket.trial.get("winner") or ""))
    if now == SETTLED and winner is not None:
        return (f"{side(winner)} ({who(winner)}) was chosen. "
                f"{ticket.trial.get('reason') or ''}").strip()
    return ""


def write_diff(project: Project, ticket: Ticket, entrant: Ticket
               ) -> Optional[str]:
    """The entrant's changes in a file to show; its path, or None when it
    has made none.  The chosen one's are the ticket's own."""
    name = ticket.id if ticket.trial.get("winner") == entrant.id \
        else entrant.id
    diff = branches.ticket_diff(project.workspace_dir, name)
    if not diff.strip():
        return None
    folder = project.run_dir(entrant.id)
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, "changes.diff")
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(diff)
    return path

