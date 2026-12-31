# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Martin J. Gallagher
"""What a project and a ticket are, and what a ticket's design document needs.

Nothing here touches the disk or a terminal: :mod:`yardarm.store` saves
these, :mod:`yardarm.engine` moves them along, :mod:`yardarm.app` shows
them.

**The board.**  A ticket is always in one of six columns.  The system moves
tickets Backlog -> In Process -> Testing -> Review, or to Blocked when it
needs a person; only a person moves a ticket from Review to Done, and a
person may move any ticket anywhere.

**The design document.**  Every ticket is written up as a design document
before anyone builds it: the fields in :data:`DESIGN_FIELDS`, each with a
bar it has to clear (:func:`design_problems`).  The design stage has the
agent fill them in, and keeps sending it back to the fields that fall short
until every one of them clears its bar.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Dict, List, Optional, Tuple

if TYPE_CHECKING:
    from .agent import Usage

# ---------------------------------------------------------------------------
# The board's columns
# ---------------------------------------------------------------------------

BACKLOG = "backlog"
IN_PROCESS = "in_process"
TESTING = "testing"
REVIEW = "review"
BLOCKED = "blocked"
DONE = "done"
#: Put aside by a person: never worked on, never merged, kept so that it can
#: be brought back.  It has no lane of its own; the board shows it at the foot
#: of the Done lane (:func:`lane`).
CANCELLED = "cancelled"

#: The columns, left to right, with their titles.
COLUMNS: List[Tuple[str, str]] = [
    (BACKLOG, "Backlog"),
    (IN_PROCESS, "In Process"),
    (TESTING, "Testing"),
    (REVIEW, "Review"),
    (BLOCKED, "Blocked"),
    (DONE, "Done"),
]
COLUMN_KEYS = [key for key, _ in COLUMNS]
#: Every place a ticket can be: the board's columns, and Cancelled.
ALL_COLUMNS: List[Tuple[str, str]] = COLUMNS + [(CANCELLED, "Cancelled")]
ALL_COLUMN_KEYS = [key for key, _ in ALL_COLUMNS]
COLUMN_TITLES = dict(ALL_COLUMNS)

#: The columns of tickets nobody works on any more: finished, or put aside.
FINISHED_COLUMNS = (DONE, CANCELLED)

#: The columns the system works on by itself: a ticket in one of these, in a
#: project that is running, gets worked on.
WORK_COLUMNS = (BACKLOG, IN_PROCESS, TESTING)

#: The columns that wait for a person.
HUMAN_COLUMNS = (REVIEW, BLOCKED)

PRIORITIES = ("high", "normal", "low")
PRIORITY_ORDER = {name: index for index, name in enumerate(PRIORITIES)}

# Project states.
RUNNING = "running"
PAUSED = "paused"

# Design states.
DESIGN_PENDING = "pending"        # not written yet, or sent back for more
#: Every field clears its bar; the design review reads it next (DB-042).
DESIGN_REVIEW = "review"
DESIGN_COMPLETE = "complete"      # cleared its bars, and its review
DESIGN_STATES = (DESIGN_PENDING, DESIGN_REVIEW, DESIGN_COMPLETE)

# The stages of work an agent run can be.
STAGE_DESIGN = "design"
STAGE_IMPLEMENT = "implement"
STAGE_TEST = "test"
STAGE_PLAN = "plan"
STAGE_MOTIF = "motif"
#: Reviewing a code ticket's diff, after it passed testing.
STAGE_REVIEW = "review"
#: Reviewing a code ticket's design document, once it clears its bars and
#: before it is built (DB-042).
STAGE_DESIGN_REVIEW = "design_review"
#: Asking the owner about the requirements, before planning.
STAGE_QUESTIONS = "questions"
#: A whole manual's three steps: its outline, its chapters written side by
#: side, and one editor over the lot.
STAGE_OUTLINE = "outline"
STAGE_CHAPTER = "chapter"
STAGE_EDIT = "edit"

# What a ticket is for: the program, or its manual.  A docs ticket needs no
# design document; it is written and checked against the manual's rules.
KIND_CODE = "code"
KIND_DOCS = "docs"
KINDS = (KIND_CODE, KIND_DOCS)
#: Working out how a person starts the project (see :mod:`yardarm.launch`).
STAGE_LAUNCH = "launch"
#: Reading what sent tickets back, for the rules that would have saved it
#: (see :mod:`yardarm.shipslog`).
STAGE_SHIPSLOG = "shipslog"

#: Comparing the work of a ticket's sea trials (see :mod:`yardarm.trials`).
STAGE_JUDGE = "judge"

STAGE_VERBS = {
    STAGE_DESIGN: "designing",
    STAGE_IMPLEMENT: "implementing",
    STAGE_TEST: "testing",
    STAGE_REVIEW: "reviewing",
    STAGE_DESIGN_REVIEW: "reviewing the design",
    STAGE_PLAN: "planning",
    STAGE_QUESTIONS: "asking about the requirements",
    STAGE_OUTLINE: "outlining the manual",
    STAGE_CHAPTER: "writing chapters",
    STAGE_EDIT: "editing the manual",
    STAGE_MOTIF: "suggesting motifs",
    STAGE_LAUNCH: "finding how to start",
    STAGE_SHIPSLOG: "reading what sent tickets back",
    STAGE_JUDGE: "judging the sea trials",
}

# Who wrote a comment.
AUTHOR_HUMAN = "you"
AUTHOR_AGENT = "agent"
AUTHOR_SYSTEM = "yardarm"


def column_title(key: str) -> str:
    return COLUMN_TITLES.get(key, key)


def lane(key: str) -> str:
    """The board column a ticket in ``key`` is drawn in."""
    return DONE if key == CANCELLED else key


# ---------------------------------------------------------------------------
# The design document
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class FieldSpec:
    """One field of a ticket's design document and the bar it must clear.

    ``kind`` is ``text`` (prose) or ``list`` (separate items).  A text field
    needs ``min_chars``; a list needs ``min_items`` items of ``item_chars``
    each.  ``none_ok`` lets a list say "None" -- dependencies may truly be
    none -- and ``required`` False leaves a field optional.
    """

    key: str
    title: str
    kind: str
    guidance: str
    min_chars: int = 0
    min_items: int = 0
    item_chars: int = 0
    none_ok: bool = False
    required: bool = True


DESIGN_FIELDS: Tuple[FieldSpec, ...] = (
    FieldSpec("summary", "Summary", "text",
              "What this ticket delivers and why it matters, in one solid "
              "paragraph a newcomer could act on.", min_chars=150),
    FieldSpec("background", "Background and context", "text",
              "Which of the project's requirements this serves (quote or "
              "name them), what exists in the code today, and why the work "
              "is needed now.", min_chars=250),
    FieldSpec("goals", "Goals", "list",
              "The outcomes this ticket must achieve, one per item, each "
              "specific and observable.", min_items=3, item_chars=30),
    FieldSpec("non_goals", "Non-goals", "list",
              "What is deliberately out of scope, so the work stays bounded.",
              min_items=2, item_chars=20),
    FieldSpec("design", "Technical design", "text",
              "The approach in detail: the files and modules to create or "
              "change, data structures and formats, interfaces and function "
              "signatures, control flow, error handling and edge cases.",
              min_chars=900),
    FieldSpec("user_experience", "User experience", "text",
              "How a user or caller meets this change: commands, screens, "
              "API calls, messages and errors, with an example.",
              min_chars=200),
    FieldSpec("acceptance_criteria", "Acceptance criteria", "list",
              "Testable pass/fail statements; when all hold, the ticket is "
              "done.", min_items=5, item_chars=40),
    FieldSpec("test_plan", "Test plan", "list",
              "The tests to write or run -- unit, integration, manual -- "
              "with what each one checks.", min_items=4, item_chars=40),
    FieldSpec("dependencies", "Dependencies", "list",
              "Other tickets, libraries, services, data or decisions this "
              "needs; say \"None\" if there are none.",
              min_items=1, item_chars=4, none_ok=True),
    FieldSpec("risks", "Risks and mitigations", "list",
              "What could go wrong and how the design guards against it.",
              min_items=2, item_chars=40),
    FieldSpec("open_questions", "Open questions", "list",
              "Anything still undecided; say \"None\" if nothing is.",
              min_items=0, item_chars=0, none_ok=True, required=False),
    FieldSpec("estimate", "Estimate", "text",
              "XS, S, M, L or XL, then a sentence on why.", min_chars=20),
)

FIELD_BY_KEY = {spec.key: spec for spec in DESIGN_FIELDS}
DESIGN_KEYS = [spec.key for spec in DESIGN_FIELDS]

#: Text that means a field has not really been filled in.
PLACEHOLDER = re.compile(
    r"^\s*(tbd|tbc|todo|n/?a|none yet|\?+|\.\.\.|-+|lorem ipsum.*|"
    r"to be (determined|decided|written|confirmed))\s*\.?\s*$",
    re.IGNORECASE)
NONE_TEXT = re.compile(r"^\s*(none|no dependencies|nothing)\b",
                       re.IGNORECASE)
ESTIMATE = re.compile(r"^\s*(XS|S|M|L|XL)\b")


def as_items(value: Any) -> List[str]:
    """A list field's value as a list of strings, however it arrived.

    An agent may answer with a list, or with one string of bullets; a person
    edits a list as lines of text.  All three come out as items.
    """
    if value is None:
        return []
    if isinstance(value, (list, tuple)):
        items = [str(item).strip() for item in value]
    else:
        items = []
        for line in str(value).split("\n"):
            line = re.sub(r"^\s*(?:[-*\u2022]|\d+[.)])\s+", "", line).strip()
            if line:
                items.append(line)
    return [item for item in items if item]


def as_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, (list, tuple)):
        return "\n".join(f"- {item}" for item in as_items(value))
    return str(value).strip()


def normalise_design(raw: Dict[str, Any]) -> Dict[str, Any]:
    """Only the known fields, each in the shape its kind calls for."""
    out: Dict[str, Any] = {}
    for spec in DESIGN_FIELDS:
        if spec.key not in raw:
            continue
        value = raw[spec.key]
        out[spec.key] = as_items(value) if spec.kind == "list" \
            else as_text(value)
    return out


def field_problems(spec: FieldSpec, value: Any) -> List[str]:
    """What is wrong with one field's value; empty when it clears its bar."""
    if spec.kind == "text":
        text = as_text(value)
        if not text or PLACEHOLDER.match(text):
            return ([f"{spec.title} is empty."] if spec.required else [])
        problems = []
        if len(text) < spec.min_chars:
            problems.append(f"{spec.title} is too thin: {len(text)} "
                            f"characters, needs at least {spec.min_chars}.")
        if spec.key == "estimate" and not ESTIMATE.match(text):
            problems.append("Estimate must start with XS, S, M, L or XL.")
        return problems
    items = as_items(value)
    if spec.none_ok and len(items) == 1 and NONE_TEXT.match(items[0]):
        return []
    real = [item for item in items if not PLACEHOLDER.match(item)]
    if not real:
        if not spec.required or spec.min_items == 0:
            return []
        return [f"{spec.title} is empty."]
    problems = []
    if len(real) < spec.min_items:
        problems.append(f"{spec.title} has {len(real)} item"
                        f"{'' if len(real) == 1 else 's'}, needs at least "
                        f"{spec.min_items}.")
    short = [i + 1 for i, item in enumerate(real)
             if len(item) < spec.item_chars]
    if short:
        listed = ", ".join(str(n) for n in short[:5])
        problems.append(f"{spec.title}: item{'s' if len(short) > 1 else ''} "
                        f"{listed} too short to be useful (under "
                        f"{spec.item_chars} characters).")
    return problems


def design_problems(design: Dict[str, Any]) -> List[str]:
    """Every shortfall in a design document; empty when it is complete."""
    problems: List[str] = []
    for spec in DESIGN_FIELDS:
        problems.extend(field_problems(spec, design.get(spec.key)))
    return problems


def weak_fields(design: Dict[str, Any]) -> List[str]:
    """The keys of the fields that do not clear their bar."""
    return [spec.key for spec in DESIGN_FIELDS
            if field_problems(spec, design.get(spec.key))]


# ---------------------------------------------------------------------------
# Tickets
# ---------------------------------------------------------------------------

@dataclass
class Ticket:
    """One ticket: what it asks for, its design, where it is, what happened."""

    id: str
    title: str
    description: str = ""
    priority: str = "normal"
    column: str = BACKLOG
    created: float = 0.0
    updated: float = 0.0
    design: Dict[str, Any] = field(default_factory=dict)
    design_status: str = DESIGN_PENDING
    design_problems: List[str] = field(default_factory=list)
    design_attempts: int = 0
    attempts: int = 0
    #: Rounds of fixing given after failing testing ``max_attempts`` times
    #: (DB-033); a person moving the ticket starts it again.
    fix_rounds: int = 0
    #: How complex the ticket is -- "simple", "moderate" or "complex" -- as
    #: its designer rated it, and as a person set it, which wins; it can
    #: choose the model that builds, tests and reviews it (DB-049).
    complexity: str = ""
    complexity_owner: str = ""
    retry_after: float = 0.0
    notes: List[Dict[str, Any]] = field(default_factory=list)
    comments: List[Dict[str, Any]] = field(default_factory=list)
    history: List[Dict[str, Any]] = field(default_factory=list)
    runs: List[Dict[str, Any]] = field(default_factory=list)
    #: Every run of the project's own checks on this ticket: {time,
    #: command, exit, seconds, outcome, after, log}.
    checks: List[Dict[str, Any]] = field(default_factory=list)
    #: Every time it was sent back to be built again, never written over:
    #: {time, kind, stage, run, detail, summary, findings, landing}, the kind
    #: one of :data:`yardarm.shipslog.KINDS`, the findings a code review's
    #: blocking ones (DB-058).
    failures: List[Dict[str, Any]] = field(default_factory=list)
    #: Passed testing, and waits in Testing for the code review.
    review_pending: bool = False
    #: What the last code review found: {focus, file, line, problem,
    #: blocking}.
    findings: List[Dict[str, Any]] = field(default_factory=list)
    #: The ticket's branch as the last code review that asked for changes
    #: saw it: the next review is shown what changed since (DB-042).
    review_commit: str = ""
    #: What the last design review found: {file (the field), problem,
    #: blocking} (DB-042).
    design_findings: List[Dict[str, Any]] = field(default_factory=list)
    #: A docs ticket for the whole manual, written in three steps: an
    #: outline, a writer for each chapter, an editor.
    whole_manual: bool = False
    #: That outline -- {story, parts: [{title, file, chapters: [{file,
    #: title, id, covers}]}]} -- and the chapters written so far.
    outline: Dict[str, Any] = field(default_factory=dict)
    chapters_done: List[str] = field(default_factory=list)
    #: A follow-up docs ticket's checklist: each merged ticket it covers,
    #: {ticket, title, criteria}, its acceptance criteria to be found in
    #: the manual.
    checklist: List[Dict[str, Any]] = field(default_factory=list)
    #: The run going on right now -- {stage, started, run} -- or None.  Kept
    #: on disk so a crash shows what was interrupted; cleared on load.
    active: Optional[Dict[str, Any]] = None
    #: ``code`` or ``docs`` (:data:`KINDS`).
    kind: str = KIND_CODE
    #: Set when a person moved the ticket to Done but the workspace had
    #: moved on since it was tested: it is being re-tested on top of the
    #: workspace, and is merged and put in Done the moment it passes.
    land_on_pass: bool = False
    #: The ticket's tokens when a person last moved it: the cap on tokens
    #: per ticket counts from here, so moving it back gives it a fresh go.
    budget_from: int = 0
    #: Held by a person: no run starts on it, and auto-approve leaves it,
    #: until it is released; the rest of the project carries on.
    held: bool = False
    #: The ids of the tickets that must be Done before this one can start.
    depends_on: List[str] = field(default_factory=list)
    #: In Blocked only to wait for ``depends_on``: it goes back to
    #: ``wait_from`` by itself once they are all finished.
    waiting: bool = False
    wait_from: str = ""
    #: How this ticket's agent says the project is started, with its work.
    run_command: str = ""
    #: The merged work's command when the ticket's branch last took that
    #: work in; None before 0.24.1, or when it has not been noted.
    run_base: Optional[str] = None
    #: Its sea trials, or on an entrant what it is an entrant of (DB-060);
    #: :mod:`yardarm.trials` says what is in it.
    trial: Dict[str, Any] = field(default_factory=dict)

    @property
    def usage(self) -> "Usage":
        """Every token its runs used, as the agents reported them."""
        from .agent import Usage
        total = Usage()
        for run in self.runs:
            total = total + Usage.from_dict(run.get("usage"))
        return total

    @property
    def is_docs(self) -> bool:
        return self.kind == KIND_DOCS

    @property
    def number(self) -> int:
        # An entrant's id has a letter after the number: TA-003-A.
        match = re.search(r"(\d+)(?:-[A-Z])?$", self.id)
        return int(match.group(1)) if match else 0

    @property
    def trial_of(self) -> str:
        """The ticket this is an entrant of, or ""."""
        return str(self.trial.get("of") or "")

    @property
    def design_complete(self) -> bool:
        return self.design_status == DESIGN_COMPLETE

    @property
    def design_in_review(self) -> bool:
        """Its design clears every bar and waits for the design review."""
        return self.design_status == DESIGN_REVIEW

    def sort_key(self) -> Tuple[int, int]:
        return (PRIORITY_ORDER.get(self.priority, 1), self.number)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "title": self.title,
            "description": self.description,
            "priority": self.priority,
            "column": self.column,
            "created": self.created,
            "updated": self.updated,
            "design_status": self.design_status,
            "design_problems": list(self.design_problems),
            "design_attempts": self.design_attempts,
            "design": {key: self.design[key] for key in DESIGN_KEYS
                       if key in self.design},
            "attempts": self.attempts,
            "fix_rounds": self.fix_rounds,
            "complexity": self.complexity,
            "complexity_owner": self.complexity_owner,
            "retry_after": self.retry_after,
            "notes": list(self.notes),
            "comments": list(self.comments),
            "history": list(self.history),
            "runs": list(self.runs),
            "checks": list(self.checks),
            "failures": list(self.failures),
            "review_pending": self.review_pending,
            "findings": list(self.findings),
            "review_commit": self.review_commit,
            "design_findings": list(self.design_findings),
            "whole_manual": self.whole_manual,
            "outline": dict(self.outline),
            "chapters_done": list(self.chapters_done),
            "checklist": list(self.checklist),
            "active": self.active,
            "kind": self.kind,
            "land_on_pass": self.land_on_pass,
            "budget_from": self.budget_from,
            "held": self.held,
            "depends_on": list(self.depends_on),
            "run_command": self.run_command,
            "run_base": self.run_base,
            "trial": dict(self.trial),
            "waiting": self.waiting,
            "wait_from": self.wait_from,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "Ticket":
        ticket = cls(id=str(data.get("id", "")),
                     title=str(data.get("title", "")))
        ticket.description = str(data.get("description", "") or "")
        priority = data.get("priority", "normal")
        ticket.priority = priority if priority in PRIORITIES else "normal"
        column = data.get("column", BACKLOG)
        ticket.column = column if column in ALL_COLUMN_KEYS else BACKLOG
        ticket.created = float(data.get("created", 0) or 0)
        ticket.updated = float(data.get("updated", 0) or 0)
        ticket.design = normalise_design(data.get("design") or {})
        status = data.get("design_status", DESIGN_PENDING)
        ticket.design_status = status if status in DESIGN_STATES \
            else DESIGN_PENDING
        ticket.design_problems = [str(p) for p in
                                  data.get("design_problems") or []]
        ticket.design_attempts = int(data.get("design_attempts", 0) or 0)
        ticket.attempts = int(data.get("attempts", 0) or 0)
        ticket.fix_rounds = int(data.get("fix_rounds", 0) or 0)
        ticket.complexity = _complexity(data.get("complexity"))
        ticket.complexity_owner = _complexity(data.get("complexity_owner"))
        ticket.retry_after = float(data.get("retry_after", 0) or 0)
        ticket.notes = list(data.get("notes") or [])
        ticket.comments = list(data.get("comments") or [])
        ticket.history = list(data.get("history") or [])
        ticket.runs = list(data.get("runs") or [])
        ticket.checks = [c for c in data.get("checks") or []
                         if isinstance(c, dict)]
        failures = data.get("failures")
        ticket.failures = [f for f in (failures if isinstance(failures, list)
                                       else []) if isinstance(f, dict)]
        ticket.review_pending = data.get("review_pending") is True
        ticket.findings = [f for f in data.get("findings") or []
                           if isinstance(f, dict)]
        ticket.review_commit = str(data.get("review_commit") or "")
        ticket.design_findings = [f for f in data.get("design_findings")
                                  or [] if isinstance(f, dict)]
        ticket.whole_manual = data.get("whole_manual") is True
        outline = data.get("outline")
        ticket.outline = outline if isinstance(outline, dict) else {}
        ticket.chapters_done = [str(c) for c in data.get("chapters_done")
                                or []]
        ticket.checklist = [c for c in data.get("checklist") or []
                            if isinstance(c, dict)]
        active = data.get("active")
        ticket.active = active if isinstance(active, dict) else None
        kind = data.get("kind", KIND_CODE)
        ticket.kind = kind if kind in KINDS else KIND_CODE
        ticket.land_on_pass = bool(data.get("land_on_pass", False))
        try:
            ticket.budget_from = max(0, int(data.get("budget_from", 0) or 0))
        except (TypeError, ValueError):
            ticket.budget_from = 0
        ticket.held = bool(data.get("held", False))
        ticket.run_command = str(data.get("run_command") or "")
        base = data.get("run_base")
        ticket.run_base = base if isinstance(base, str) else None
        trial = data.get("trial")
        ticket.trial = trial if isinstance(trial, dict) else {}
        ticket.depends_on = [str(d) for d in data.get("depends_on") or []
                             if str(d).strip()]
        ticket.waiting = bool(data.get("waiting", False))
        wait_from = data.get("wait_from", "")
        ticket.wait_from = wait_from if wait_from in WORK_COLUMNS else ""
        return ticket


def project_key(name: str) -> str:
    """A short upper-case key for ticket numbers: "Todo app" -> "TA"."""
    words = re.findall(r"[A-Za-z0-9]+", name)
    if not words:
        return "DB"
    if len(words) == 1:
        letters = re.sub(r"[^A-Za-z]", "", words[0])[:3]
        return (letters or "DB").upper()
    return "".join(word[0] for word in words[:4]).upper()


def slugify(name: str) -> str:
    """A directory name for a project: "Todo App!" -> "todo-app"."""
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
    return slug[:60].strip("-") or "project"


def outline_chapters(outline: Dict[str, Any]) -> List[Dict[str, str]]:
    """A manual's outline's chapters, in reading order."""
    out: List[Dict[str, str]] = []
    for part in outline.get("parts") or []:
        if isinstance(part, dict):
            out += [c for c in part.get("chapters") or []
                    if isinstance(c, dict) and c.get("file")]
    return out


def chapters_to_write(ticket: "Ticket") -> List[int]:
    """Which of a whole-manual ticket's chapters are still to be written:
    their numbers in the outline, counting from 1."""
    done = set(ticket.chapters_done)
    return [n for n, chapter in enumerate(outline_chapters(ticket.outline), 1)
            if chapter["file"] not in done]


COMPLEXITIES = ("simple", "moderate", "complex")


def _complexity(value: object) -> str:
    """``value`` as one of :data:`COMPLEXITIES`, or ""."""
    text = str(value or "").strip().lower()
    return text if text in COMPLEXITIES else ""


def complexity_of(ticket: "Ticket") -> str:
    """How complex ``ticket`` is: a person's say, else its designer's."""
    return ticket.complexity_owner or ticket.complexity
