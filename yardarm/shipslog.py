# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Martin J. Gallagher
"""The ship's log: a project learns from its own rework (DB-058).

What sent each code ticket back to be built again is kept on the ticket
(:attr:`yardarm.model.Ticket.failures`).  View > Ship's log has an agent read
all of a project's, group the ones that recur, and propose one short rule for
each group.  The owner accepts, edits or rejects each; an accepted rule goes
under **Lessons** in the project's AGENTS.md, which every run reads.

The agent only groups and words.  Which failures exist, how many tickets a
rule's evidence covers and what the rework cost are worked out here, from the
tickets, so that a rule cannot claim evidence there is none of.

The rules are kept in the project's ``shipslog.json``, whatever became of
them, with the failures behind each and when it was decided: a rejected one
is not proposed again, and a later count can tell whether an accepted one
helped.
"""

from __future__ import annotations

import json
import math
import os
import re
from dataclasses import dataclass
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

from . import model
from .agent import Usage
from .model import Ticket
from .prompts import extract_json
from .store import Project, atomic_write, read_json, write_json

#: What sent a ticket back: (kind, how it is said).
KINDS: Dict[str, str] = {
    "test": "the tester failed it",
    "tester": "the tester changed the program",
    "checks": "the project's checks failed",
    "start": "the program did not start",
    "review": "the code review asked for changes",
}
#: How the comments of tickets from before 0.25.0 start, for each kind.
OLD_HEADINGS: Tuple[Tuple[str, str], ...] = (
    ("Tests failed: ", "test"),
    ("Testing failed: ", "tester"),
    ("Checks failed: ", "checks"),
    ("The program did not start: ", "start"),
    ("Review asked for changes: ", "review"),
)

#: The fewest tickets a rule's evidence must cover.
FEWEST_TICKETS = 2
#: The most rules one reading proposes, and that Lessons holds: every run
#: pays to read them.
MOST_PROPOSED = 5
MOST_LESSONS = 10
#: The longest a rule may be, and what each failure and all of them together
#: may take of the prompt, in characters.
RULE_CHARS = 300
FAILURE_CHARS = 900
EVIDENCE_CHARS = 60_000

PROPOSED, ACCEPTED, REJECTED = "proposed", "accepted", "rejected"
STATES = (PROPOSED, ACCEPTED, REJECTED)

HEADING = "## Lessons"
INTRO = ("What sent earlier tickets back, as rules the owner has agreed to "
         "(View > Ship's log).")


@dataclass
class Failure:
    """One time a ticket was sent back."""

    id: str                      # "TA-003/2": the ticket, and which one
    ticket: str
    kind: str
    time: float
    text: str


def _number(value: Any) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return 0.0
    return float(value) if math.isfinite(value) else 0.0


def _text_of(record: Dict[str, Any]) -> str:
    """What a failure kept on a ticket says: its blocking findings, or its
    detail and what came with it."""
    found = [f for f in record.get("findings") or [] if isinstance(f, dict)] \
        if isinstance(record.get("findings"), list) else []
    if found:
        return "\n".join(
            (f"{f['file']}: " if f.get("file") else "")
            + str(f.get("problem") or "") for f in found)
    return "\n".join(str(record[key]) for key in ("detail", "summary")
                     if record.get(key))


def failures_of(ticket: Ticket) -> List[Failure]:
    """Every time ``ticket`` was sent back, oldest first.  What happened
    before 0.25.0 is read from the comments yardarm left."""
    kept = [f for f in ticket.failures if isinstance(f, dict)]
    begun = min((_number(f.get("time")) for f in kept), default=math.inf)
    found: List[Tuple[float, str, str]] = []
    for comment in ticket.comments:
        if not isinstance(comment, dict) \
                or comment.get("author") == model.AUTHOR_HUMAN \
                or not comment.get("stage") \
                or _number(comment.get("time")) >= begun:
            continue
        text = str(comment.get("text") or "")
        for heading, kind in OLD_HEADINGS:
            if text.startswith(heading):
                found.append((_number(comment.get("time")), kind,
                              text[len(heading):]))
    found += [(_number(f.get("time")), str(f.get("kind")), _text_of(f))
              for f in kept if str(f.get("kind")) in KINDS]
    return [Failure(f"{ticket.id}/{n}", ticket.id, kind, when, text.strip())
            for n, (when, kind, text) in enumerate(found, 1)]


def gather(tickets: Iterable[Ticket]) -> List[Failure]:
    """Every failure of the code tickets, oldest first."""
    found = [failure for ticket in tickets if not ticket.is_docs
             for failure in failures_of(ticket)]
    return sorted(found, key=lambda f: (f.time, f.id))


def built(tickets: Iterable[Ticket]) -> Set[str]:
    """The code tickets that have been built at least once: what a rule's
    count is out of."""
    return {t.id for t in tickets if not t.is_docs
            and (t.trial.get("winner") or any(isinstance(run, dict) and run.get("outcome") == "done"
                    and run.get("stage") == model.STAGE_IMPLEMENT
                    for run in t.runs))}


def enough(failures: List[Failure]) -> bool:
    """Whether anything could recur: failures of two tickets or more."""
    return len({f.ticket for f in failures}) >= FEWEST_TICKETS


def evidence(failures: List[Failure]) -> Tuple[str, int]:
    """The failures as the agent is given them, a JSON object a line, and
    how many of the oldest were left out for length."""
    lines: List[str] = []
    room = EVIDENCE_CHARS
    for failure in reversed(failures):
        text = failure.text
        if len(text) > FAILURE_CHARS:
            text = text[:FAILURE_CHARS].rstrip() + " [cut short]"
        line = json.dumps({"id": failure.id, "ticket": failure.ticket,
                           "what": KINDS[failure.kind], "said": text},
                          ensure_ascii=False)
        if len(line) + 1 > room:
            break
        room -= len(line) + 1
        lines.append(line)
    return "\n".join(reversed(lines)), len(failures) - len(lines)


def rework(tickets: Iterable[Ticket], failures: Iterable[Failure]
           ) -> Optional[int]:
    """About how many tokens followed from ``failures``: for each, those of
    the ticket's runs from then until it was next sent back or reached
    Review.  None when no such run reported any."""
    of = {t.id: t for t in tickets}
    total: Optional[int] = None
    for failure in failures:
        ticket = of.get(failure.ticket)
        if ticket is None:
            continue
        ends = [f.time for f in failures_of(ticket) if f.time > failure.time]
        ends += [_number(move.get("time")) for move in ticket.history
                 if isinstance(move, dict) and move.get("to") == model.REVIEW
                 and _number(move.get("time")) > failure.time]
        until = min(ends, default=math.inf)
        for run in ticket.runs:
            if not isinstance(run, dict) or not \
                    failure.time <= _number(run.get("started")) < until:
                continue
            try:
                used = Usage.from_dict(run.get("usage"))
            except (TypeError, ValueError, OverflowError):
                continue
            if used.reported:
                total = (total or 0) + used.tokens
    return total


# ---------------------------------------------------------------------------
# The rules
# ---------------------------------------------------------------------------

def one_line(text: str) -> str:
    """A rule as one plain line: no heading, bullet or line break of its
    own, so that it cannot be more than a bullet in AGENTS.md."""
    text = re.sub(r"[\x00-\x1f\x7f\u2028\u2029]+", " ", text)
    return re.sub(r"^(?:[#>*+-]+\s+)+", "", " ".join(text.split()))


def _same(text: str) -> str:
    """``text`` for comparing: its words alone."""
    return " ".join(re.findall(r"\w+", text.lower()))


def path_of(project: Project) -> str:
    return os.path.join(project.path, "shipslog.json")


def load(project: Project) -> List[Dict[str, Any]]:
    """The project's rules, oldest first; any that cannot be read left
    out."""
    data = read_json(path_of(project))
    items = data.get("rules") if isinstance(data, dict) else None
    return [r for r in (items if isinstance(items, list) else [])
            if isinstance(r, dict) and isinstance(r.get("id"), int)
            and isinstance(r.get("rule"), str) and r.get("state") in STATES]


def save(project: Project, rules: List[Dict[str, Any]]) -> None:
    write_json(path_of(project), {"rules": rules})


def in_state(rules: List[Dict[str, Any]], state: str
             ) -> List[Dict[str, Any]]:
    return [r for r in rules if r["state"] == state]


def propose(answer: str, tickets: List[Ticket],
            known: List[Dict[str, Any]], when: float
            ) -> Optional[List[Dict[str, Any]]]:
    """The rules in an agent's ``answer`` that hold up, ready to be kept;
    None when it gave no JSON object with rules.

    One is dropped when it is empty or too long, was already proposed,
    accepted or rejected, or when the failures it names are not real ones of
    two tickets or more.
    """
    data = extract_json(answer, ("rules",))
    if data is None or not isinstance(data.get("rules"), list):
        return None
    real = {f.id: f for f in gather(tickets)}
    tried = built(tickets)
    seen = {_same(str(r.get(key) or "")) for r in known
            for key in ("rule", "first")}
    number = max((r["id"] for r in known), default=0)
    out: List[Dict[str, Any]] = []
    for item in data["rules"]:
        if not isinstance(item, dict) or len(out) >= MOST_PROPOSED:
            continue
        rule = one_line(str(item.get("rule") or ""))
        named = item.get("failures")
        cited = [real[i] for i in dict.fromkeys(
            str(n) for n in (named if isinstance(named, list) else []))
            if i in real]
        of = sorted({f.ticket for f in cited})
        if not _same(rule) or len(rule) > RULE_CHARS or _same(rule) in seen \
                or len(of) < FEWEST_TICKETS:
            continue
        seen.add(_same(rule))
        number += 1
        out.append({
            "id": number, "rule": rule, "first": rule,
            "why": one_line(str(item.get("why") or ""))[:RULE_CHARS],
            "state": PROPOSED, "proposed": when, "decided": None,
            "failures": [f.id for f in cited], "tickets": of,
            "built": len(tried | set(of)),
            "tokens": rework(tickets, cited)})
    return out


# ---------------------------------------------------------------------------
# AGENTS.md
# ---------------------------------------------------------------------------

def _section(lines: List[str]) -> Optional[Tuple[int, int]]:
    """Where the Lessons section is: the line after its heading, and the
    line after its last; None when there is none.  Headings inside a code
    block are not headings."""
    start: Optional[int] = None
    fence = ""
    for index, line in enumerate(lines):
        mark = re.match(r" {0,3}(```|~~~)", line)
        if mark:
            fence = "" if fence == mark.group(1) else fence or mark.group(1)
        elif not fence and re.match(r"#{1,2}\s", line):
            if start is not None:
                return start, index
            if re.fullmatch(r"##\s+lessons\s*#*\s*", line, re.I):
                start = index + 1
    return None if start is None else (start, len(lines))


def lessons(text: str) -> List[str]:
    """The rules under Lessons in an AGENTS.md."""
    lines = text.split("\n")
    where = _section(lines)
    if where is None:
        return []
    return [line[2:].strip() for line in lines[where[0]:where[1]]
            if line.startswith(("- ", "* "))]


def with_lesson(text: str, rule: str) -> str:
    """``text``, an AGENTS.md, with ``rule`` under Lessons, the section made
    at its end if there is none; nothing else in it is touched."""
    if _same(rule) in {_same(line) for line in lessons(text)}:
        return text
    lines = text.split("\n")
    where = _section(lines)
    if where is None:
        gap = "" if not text else "\n" if text.endswith("\n") else "\n\n"
        return f"{text}{gap}{HEADING}\n{INTRO}\n\n- {rule}\n"
    start, end = where
    last = end
    while last > start and not lines[last - 1].strip():
        last -= 1
    ends_there = last == len(lines)
    lone = last == start or not lines[last - 1].startswith(("- ", "* ", "  "))
    lines[last:last] = ([""] if lone else []) + [f"- {rule}"]
    if ends_there:                       # the text had no line break at its end
        lines.append("")
    return "\n".join(lines)


def decide(project: Project, number: int, state: str, when: float,
           text: str = "") -> str:
    """Accept rule ``number``, worded as ``text`` if given, or reject it;
    "" when done, else why not.  An accepted rule is written to AGENTS.md
    first, so that the log never says it is there when it is not."""
    rules = load(project)
    rule = next((r for r in rules if r["id"] == number), None)
    if rule is None:
        return "that rule is no longer in the log"
    if state == ACCEPTED:
        wording = one_line(text) or rule["rule"]
        if len(wording) > RULE_CHARS:
            return f"it is over {RULE_CHARS} characters: shorten it"
        project.add_conventions()
        try:
            with open(project.conventions_file, encoding="utf-8",
                      newline="") as handle:
                now = handle.read()
        except (OSError, ValueError) as exc:
            return f"AGENTS.md cannot be read ({exc})"
        if len(lessons(now)) >= MOST_LESSONS:
            return (f"Lessons in AGENTS.md holds {MOST_LESSONS} already, and "
                    f"every run reads them: take one out first (C)")
        fresh = with_lesson(now, wording)
        if fresh != now:
            atomic_write(project.conventions_file, fresh)
        rule["rule"] = wording
    rule["state"], rule["decided"] = state, when
    save(project, rules)
    return ""
