# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Martin J. Gallagher
"""How each model has done, from what the tickets record (DB-059).

Every run on a ticket keeps its stage, agent, model, outcome and tokens.
:func:`rows` totals them by agent and model, for each stage and complexity
of ticket, and works out how often the work **passed first time**:

- **Building**: the ticket's first build that ran to an end then reached
  Review with no failure on the way -- no tester, project check, start check
  or code review sent it back -- and the owner did not send it back from
  there.
- **Design**: the first design cleared every bar, and its design review.

A first try still on its way, or one a person took back before it was
judged, is not counted either way.  Testing and the reviews have no pass
rate: a tester that fails a ticket may well be right.

A ticket's sea trials count as two tickets, one for each entrant: the
fairest comparison there is.  Only code tickets count; a manual's tickets go through other steps.
Planning and questions belong to no ticket, so they are not here.

:func:`suggestions` compares the model in use with the others the same agent
has used, and offers one only when chance is a poor explanation for the
difference.  Nothing here starts an agent or changes a setting.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

from . import model, models
from .agent import Usage
from .config import AgentProfile
from .model import Ticket

#: The stages shown, in the order a ticket goes through them.
STAGES: Tuple[Tuple[str, str], ...] = (
    (model.STAGE_DESIGN, "Design"),
    (model.STAGE_DESIGN_REVIEW, "Design review"),
    (model.STAGE_IMPLEMENT, "Building"),
    (model.STAGE_TEST, "Testing"),
    (model.STAGE_REVIEW, "Code review"),
)
#: The stages whose first tries are judged.
JUDGED = (model.STAGE_DESIGN, model.STAGE_IMPLEMENT)
#: Outcomes that say nothing of the agent's work: it never got to finish.
NOT_COUNTED = ("running", "stopped", "interrupted", "could not start",
               "out of tokens")
#: The fewest judged tickets a pass rate needs before it is compared.
ENOUGH = 5
#: How likely a difference may be by chance alone and still be suggested.
CHANCE = 0.1


@dataclass
class Row:
    """One agent and model, at one stage, on one complexity of ticket."""

    stage: str
    complexity: str              # "" when the ticket was never rated
    agent: str
    model: str                   # "" for the agent's own default
    runs: int = 0
    tickets: int = 0
    passed: int = 0
    judged: int = 0
    #: Tokens over every run that reported them, stopped ones included.
    tokens: int = 0
    #: The tickets those tokens were spent on; 0 when none were reported.
    token_tickets: int = 0

    @property
    def per_ticket(self) -> Optional[int]:
        """Tokens a ticket; None when no run reported any."""
        if not self.token_tickets:
            return None
        return round(self.tokens / self.token_tickets)


@dataclass
class Suggestion:
    """A model that did better than the one in use."""

    agent: str
    stage: str
    role: str                    # the key in AgentProfile.models
    model: str
    passed: int
    judged: int
    current: str                 # "" for the agent's own default
    current_passed: int
    current_judged: int


def _number(value: Any) -> float:
    """``value`` as a finite number; 0 for anything else, as a damaged
    ticket file may hold."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return 0.0
    return float(value) if math.isfinite(value) else 0.0


def _runs(ticket: Ticket) -> List[Dict[str, Any]]:
    return [run for run in ticket.runs if isinstance(run, dict)]


def _tokens(run: Dict[str, Any]) -> Optional[int]:
    """The tokens a run reported, or None."""
    data = run.get("usage")
    if not isinstance(data, dict):
        return None
    try:
        used = Usage.from_dict(data)
    except (TypeError, ValueError, OverflowError):
        return None
    return used.tokens if used.reported else None


def _first(runs: List[Dict[str, Any]], stage: str
           ) -> Tuple[Optional[Dict[str, Any]], List[Dict[str, Any]], bool]:
    """The first run of ``stage`` that ran to an end; the runs after it, up
    to the next such run; and whether there was a next one."""
    found: Optional[Dict[str, Any]] = None
    after: List[Dict[str, Any]] = []
    for run in runs:
        if run.get("stage") == stage \
                and run.get("outcome") not in NOT_COUNTED:
            if found is not None:
                return found, after, True
            found = run
        elif found is not None:
            after.append(run)
    return found, after, False


def _judge_design(ticket: Ticket) -> Tuple[Optional[Dict[str, Any]],
                                           Optional[bool]]:
    """The ticket's first design, and whether it passed; None for not
    known."""
    first, after, again = _first(_runs(ticket), model.STAGE_DESIGN)
    if first is None:
        return None, None
    if first.get("outcome") != "complete":
        return first, False
    for run in after:
        if run.get("stage") == model.STAGE_DESIGN_REVIEW:
            if run.get("outcome") == "changes asked":
                return first, False
            if run.get("outcome") == "approved":
                return first, True
        elif run.get("stage") == model.STAGE_IMPLEMENT:
            return first, True              # built with no review asked for
    if not again and ticket.design_complete:
        return first, True
    return first, None


def _judge_build(ticket: Ticket) -> Tuple[Optional[Dict[str, Any]],
                                          Optional[bool]]:
    """The ticket's first build, and whether it passed; None for not
    known."""
    if ticket.trial.get("winner"):
        return None, None         # its first build was its entrants' (DB-060)
    runs = _runs(ticket)
    first, after, again = _first(runs, model.STAGE_IMPLEMENT)
    if first is None:
        return None, None
    if first.get("outcome") != "done":
        return first, False
    begun = _number(first.get("started"))
    until = math.inf
    if again:
        later = runs[runs.index(first) + 1:]
        until = min(_number(run.get("started")) for run in later
                    if run.get("stage") == model.STAGE_IMPLEMENT
                    and run.get("outcome") not in NOT_COUNTED)
    # What happened to it, oldest first; a failure sorts ahead of a pass of
    # the same moment.
    events: List[Tuple[float, int, str]] = []
    for run in after:
        if (run.get("stage"), run.get("outcome")) in (
                (model.STAGE_TEST, "failed tests"),
                (model.STAGE_TEST, "changed the program"),
                (model.STAGE_REVIEW, "changes asked")):
            events.append((_number(run.get("ended")), 0, "failed"))
    for check in ticket.checks:
        if isinstance(check, dict) and check.get("outcome") == "failed":
            events.append((_number(check.get("time")), 0, "failed"))
    for move in ticket.history:
        if not isinstance(move, dict):
            continue
        when = _number(move.get("time"))
        if move.get("to") == model.REVIEW \
                and move.get("actor") != model.AUTHOR_HUMAN:
            events.append((when, 1, "passed"))
        elif move.get("from") == model.REVIEW \
                and move.get("to") in (model.BACKLOG, model.IN_PROCESS) \
                and move.get("actor") == model.AUTHOR_HUMAN \
                and not move.get("why"):
            # With a reason, yardarm sent it there: it was marked Done and
            # its branch conflicted with other merged work.
            events.append((when, 2, "sent back"))
    passed: Optional[bool] = None
    for when, _, what in sorted(events):
        if not begun <= when <= until:
            continue
        if what == "passed":
            passed = True
        elif what == "sent back":
            return first, False
        elif passed is None:
            return first, False
        # A failure after it reached Review is the re-test on top of other
        # merged work: not this build's.
    return first, passed


def rows(tickets: Iterable[Ticket]) -> List[Row]:
    """The scorecard of ``tickets``: by stage, then complexity, then agent
    and model."""
    found: Dict[Tuple[str, str, str, str], Row] = {}
    spent: Dict[Tuple[str, str, str, str], Set[int]] = {}
    worked: Dict[Tuple[str, str, str, str], Set[int]] = {}
    shown = [stage for stage, _ in STAGES]

    def key_of(run: Dict[str, Any], complexity: str
               ) -> Tuple[str, str, str, str]:
        return (str(run.get("stage")), complexity,
                str(run.get("agent") or "?"), str(run.get("model") or ""))

    for index, ticket in enumerate(tickets):
        if ticket.is_docs:
            continue
        complexity = model.complexity_of(ticket)
        for run in _runs(ticket):
            if run.get("stage") not in shown:
                continue
            key = key_of(run, complexity)
            row = found.setdefault(key, Row(*key))
            used = _tokens(run)
            if used is not None:
                row.tokens += used
                spent.setdefault(key, set()).add(index)
            if run.get("outcome") not in NOT_COUNTED:
                row.runs += 1
                worked.setdefault(key, set()).add(index)
        for first, passed in (_judge_design(ticket), _judge_build(ticket)):
            if first is not None and passed is not None:
                row = found[key_of(first, complexity)]
                row.judged += 1
                row.passed += passed
    for key, row in found.items():
        row.tickets = len(worked.get(key, ()))
        row.token_tickets = len(spent.get(key, ()))
    order = {name: n for n, name in enumerate(models.COMPLEXITIES)}
    return sorted((row for row in found.values() if row.runs),
                  key=lambda row: (shown.index(row.stage),
                                   order.get(row.complexity, len(order)),
                                   row.agent, row.model))


def by_chance(passed: int, judged: int, other_passed: int,
              other_judged: int) -> float:
    """How likely the first would do at least this much better than the
    other if the two were really alike (Fisher's exact test, one-sided)."""
    total, good = judged + other_judged, passed + other_passed
    ways = sum(math.comb(good, n) * math.comb(total - good, judged - n)
               for n in range(passed, min(good, judged) + 1))
    return ways / math.comb(total, judged)


def suggestions(card: List[Row], profiles: Dict[str, AgentProfile]
                ) -> List[Suggestion]:
    """The models that did better than the ones in use, for the settings
    ≡ > Models keeps.  A design's model goes by its stage, a build's by the
    ticket's complexity."""
    out: List[Suggestion] = []
    places = [(model.STAGE_DESIGN, model.STAGE_DESIGN, "")] \
        + [(model.STAGE_IMPLEMENT, name, name) for name in models.COMPLEXITIES]
    for agent in sorted(profiles):
        for stage, role, complexity in places:
            totals: Dict[str, Tuple[int, int]] = {}
            for row in card:
                if (row.agent, row.stage) != (agent, stage) \
                        or (complexity and row.complexity != complexity):
                    continue
                passed, judged = totals.get(row.model, (0, 0))
                totals[row.model] = (passed + row.passed, judged + row.judged)
            now = models.choose(profiles[agent], stage, complexity)
            passed, judged = totals.get(now, (0, 0))
            if judged < ENOUGH:
                continue
            better = [(p / j, j, name, p) for name, (p, j) in totals.items()
                      if name and name != now and j >= ENOUGH
                      and p * judged > passed * j
                      and by_chance(p, j, passed, judged) <= CHANCE]
            if better:
                _, j, name, p = max(better)
                out.append(Suggestion(agent, stage, role, name, p, j, now,
                                      passed, judged))
    return out
