# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Martin J. Gallagher
"""What the agent is told at each stage, and how its answer is read back.

There are four stages:

* **design** -- write the ticket up as a design document, every field of
  :data:`dropbuild.model.DESIGN_FIELDS`, as one JSON object.  Read-only.
* **implement** -- build the ticket as designed; end with a
  ``DROPBUILD-RESULT: DONE`` or ``BLOCKED: <why>`` line.
* **test** -- check the ticket against its acceptance criteria and test
  plan; end with ``DROPBUILD-RESULT: PASS`` or ``FAIL: <why>``.
* **plan** -- propose tickets from the requirements, as one JSON object.
  Read-only.
* **launch** -- say how a person starts the project, on a
  ``DROPBUILD-RUN: <command>`` line.  Read-only.

Build and test answers may carry a ``DROPBUILD-RUN:`` line too, and do
whenever the project can be started: that is how dropbuild knows how to run
it without being told (:mod:`dropbuild.launch`).

The answer is read from the agent's *final message*.  The prompt itself is
often echoed in an agent's output, so every reader here takes the **last**
marker or JSON object it finds, never the first.
"""

from __future__ import annotations

import json
import re
from typing import Any, Dict, List, Optional, Tuple

from . import model
from .model import DESIGN_FIELDS, Ticket
from .util import stamp

RESULT_MARK = "DROPBUILD-RESULT:"
_RESULT = re.compile(r"^\s*[*`>#-]*\s*DROPBUILD-RESULT:\s*\**\s*([A-Za-z]+)"
                     r"[*`]*\s*:?\s*(.*)$")
RUN_MARK = "DROPBUILD-RUN:"
_RUN = re.compile(r"^\s*[*`>#-]*\s*DROPBUILD-RUN:\s*\**\s*(.*?)\s*$")
#: What a launch answer says when there is nothing to start.
RUN_NONE = "NONE"
_NOTHING = re.compile(r"(?i)^(none|n/a|nothing)\b|^-+$")

#: How much of the discussion goes into a prompt, newest kept.
MAX_COMMENTS = 12
#: How long a quoted comment may be.
COMMENT_CHARS = 2500


# ---------------------------------------------------------------------------
# Pieces
# ---------------------------------------------------------------------------

def render_design(design: Dict[str, Any], only: List[str] | None = None) -> str:
    """The design document as Markdown, field by field."""
    parts: List[str] = []
    for spec in DESIGN_FIELDS:
        if only is not None and spec.key not in only:
            continue
        value = design.get(spec.key)
        if spec.kind == "list":
            items = model.as_items(value)
            body = "\n".join(f"- {item}" for item in items) or "(empty)"
        else:
            body = model.as_text(value) or "(empty)"
        parts.append(f"### {spec.title}\n{body}")
    return "\n\n".join(parts)


def _notes(ticket: Ticket) -> str:
    if not ticket.notes:
        return ""
    lines = [f"- ({stamp(n.get('time'))}) {n.get('text', '')}"
             for n in ticket.notes]
    return "## Notes from the project owner\n" + "\n".join(lines)


def _discussion(ticket: Ticket) -> str:
    if not ticket.comments:
        return ""
    recent = ticket.comments[-MAX_COMMENTS:]
    lines = []
    for entry in recent:
        who = {model.AUTHOR_HUMAN: "Project owner",
               model.AUTHOR_AGENT: "Agent",
               model.AUTHOR_SYSTEM: "dropbuild"}.get(str(entry.get("author")),
                                                     entry.get("author", "?"))
        stage = entry.get("stage")
        if stage:
            who = f"{who} ({stage})"
        text = str(entry.get("text", ""))[:COMMENT_CHARS]
        lines.append(f"- [{stamp(entry.get('time'))}] {who}: {text}")
    skipped = len(ticket.comments) - len(recent)
    head = "## Discussion so far (oldest first)"
    if skipped:
        head += f" -- the {skipped} earliest comments are left out"
    return head + "\n" + "\n".join(lines)


def _ticket_header(ticket: Ticket) -> str:
    out = [f"ID: {ticket.id}", f"Title: {ticket.title}",
           f"Priority: {ticket.priority}"]
    if ticket.description.strip():
        out.append("Description from the project owner:\n"
                   + ticket.description.strip())
    else:
        out.append("Description from the project owner: (none -- work from "
                   "the title and the requirements)")
    return "\n".join(out)


def _requirements(text: str) -> str:
    text = text.strip()
    return text if text else "(No requirements have been written yet.)"


def _others(project_tickets: List[Ticket], skip: str = "") -> str:
    rows = [f"- {t.id} [{model.column_title(t.column)}] {t.title}"
            for t in sorted(project_tickets, key=lambda t: t.number)
            if t.id != skip]
    return "\n".join(rows[:80]) if rows else "(none)"


def _how_to_run() -> str:
    return ("# How a person runs it\nIf the project can be started or tried "
            "by a person as it now stands -- a program, a server, a web page, "
            "a script -- also put one line of its own in your final message, "
            "before the result line:\n"
            f"{RUN_MARK} <one shell command, run from the project's directory, "
            "that starts it>\n"
            "For a library with nothing to start, give the command that runs "
            "its demo, or its tests. Leave the line out if nothing can run "
            "yet.")


def _join(*parts: str) -> str:
    return "\n\n".join(part for part in parts if part and part.strip()) + "\n"


# ---------------------------------------------------------------------------
# The prompts
# ---------------------------------------------------------------------------

def design_prompt(name: str, requirements: str, ticket: Ticket,
                  others: List[Ticket]) -> str:
    """Ask for the ticket's design document as one JSON object.

    A design that came back short before is included as the draft to build
    on, with the list of what still falls short, so a second pass works on
    the weak fields rather than starting over.
    """
    fields = []
    for spec in DESIGN_FIELDS:
        if spec.kind == "text":
            bar = f"text, at least {spec.min_chars} characters"
        elif spec.min_items:
            bar = (f"list of at least {spec.min_items} items, each at least "
                   f"{spec.item_chars} characters")
        else:
            bar = "list, may be [\"None\"]"
        if spec.none_ok and spec.min_items:
            bar += ", or [\"None\"]"
        fields.append(f"- \"{spec.key}\" -- {spec.title} ({bar}): "
                      f"{spec.guidance}")
    draft = ""
    if ticket.design:
        draft = ("# The current draft\nImprove it; keep what is already "
                 "good.\n\n" + render_design(ticket.design))
    short = ""
    if ticket.design_problems:
        short = ("# What still falls short -- fix every one of these\n"
                 + "\n".join(f"- {p}" for p in ticket.design_problems))
    return _join(
        f"You are the design author for ticket {ticket.id} of the software "
        f"project \"{name}\". Before anyone builds this ticket it must be "
        "written up as a complete design document, with every field filled "
        "in well and in depth. The project's code is in the current "
        "directory (it may still be empty); read whatever helps. Do not "
        "create, change or delete any file.",
        "# Project requirements\n" + _requirements(requirements),
        "# Other tickets in this project (context only)\n"
        + _others(others, ticket.id),
        "# The ticket\n" + _ticket_header(ticket),
        _notes(ticket),
        _discussion(ticket),
        draft,
        short,
        "# The design document\nWrite specific, concrete detail for this "
        "project: name real files, modules, functions, data formats, "
        "commands and error messages. Be generous with detail -- these are "
        "minimums, not targets. No placeholders such as TBD.\n"
        + "\n".join(fields),
        "# Your answer\nYour final message must be exactly one JSON object "
        "with the keys " + ", ".join(f'"{s.key}"' for s in DESIGN_FIELDS)
        + ". Text fields are strings (Markdown is fine); list fields are "
        "arrays of strings. No prose before or after the object. If the "
        "ticket truly cannot be designed without a decision from the "
        "project owner, still fill in everything you can and add the key "
        "\"blocking_question\" with the question to ask.",
    )


def implement_prompt(name: str, requirements: str, ticket: Ticket,
                     others: List[Ticket]) -> str:
    return _join(
        f"You are a software engineer working on the project \"{name}\". "
        "Its code is in the current directory; you may create and change "
        "files there. Your job is to implement one ticket, as its design "
        "document describes, toward the project's requirements.",
        "# Project requirements\n" + _requirements(requirements),
        "# Other tickets in this project (context only)\n"
        + _others(others, ticket.id),
        "# Your ticket\n" + _ticket_header(ticket),
        "## Design document\n" + render_design(ticket.design),
        _notes(ticket),
        _discussion(ticket),
        "# What to do\n"
        "- Implement the ticket as designed, meeting every acceptance "
        "criterion.\n"
        "- Write the tests the test plan calls for, and run them.\n"
        "- If the discussion reports failed tests or review feedback, fix "
        "exactly that.\n"
        "- Other tickets may be in progress in this directory at the same "
        "time: change only what this ticket needs, and never revert changes "
        "you did not make.",
        _how_to_run(),
        "# Your answer\nSummarise what you changed and how you checked it. "
        "Then end your final message with one line of its own, exactly:\n"
        f"{RESULT_MARK} DONE\n"
        "or, if you cannot finish without a decision or information from "
        "the project owner:\n"
        f"{RESULT_MARK} BLOCKED: <what you need, as a question>",
    )


def test_prompt(name: str, requirements: str, ticket: Ticket,
                others: List[Ticket]) -> str:
    return _join(
        f"You are the tester for the project \"{name}\". Its code is in the "
        "current directory. Ticket " + ticket.id + " has been implemented; "
        "your job is to check that it is complete and correct.",
        "# Project requirements\n" + _requirements(requirements),
        "# The ticket\n" + _ticket_header(ticket),
        "## Design document\n" + render_design(ticket.design),
        _notes(ticket),
        _discussion(ticket),
        "# What to do\n"
        "- Run the project's tests. Write the tests the test plan calls for "
        "if they are missing, and run them.\n"
        "- Check every acceptance criterion, one by one, with evidence.\n"
        "- You may add or fix tests. Do not implement missing behaviour "
        "yourself: report it, so the ticket goes back to be built.",
        _how_to_run(),
        "# Your answer\nList each acceptance criterion with PASS or FAIL and "
        "the evidence. Then end your final message with one line of its "
        "own, exactly:\n"
        f"{RESULT_MARK} PASS\n"
        "or\n"
        f"{RESULT_MARK} FAIL: <what is wrong, specifically enough to fix>",
    )


def plan_prompt(name: str, requirements: str, tickets: List[Ticket],
                limit: int = 15) -> str:
    return _join(
        f"You are planning the work on the software project \"{name}\". "
        "Read its requirements, and the code in the current directory if "
        "there is any. Do not create, change or delete any file.",
        "# Project requirements\n" + _requirements(requirements),
        "# Tickets that already exist (do not repeat these)\n"
        + _others(tickets),
        "# What to do\n"
        f"Propose the tickets, at most {limit}, that would take the project "
        "from where it is to meeting every requirement not already covered "
        "by an existing ticket. Each ticket is one coherent piece of work "
        "a developer could finish in a day or two. Put foundations first. "
        "Give each an imperative title, a description of several sentences "
        "saying what it covers and which requirements it serves, and a "
        "priority of high, normal or low.",
        "# Your answer\nYour final message must be exactly one JSON object, "
        "with nothing before or after it:\n"
        '{"tickets": [{"title": "...", "description": "...", '
        '"priority": "normal"}]}',
    )


def launch_prompt(name: str, requirements: str) -> str:
    """Ask only how a person starts the project as it stands."""
    return _join(
        f"You are helping the owner of the software project \"{name}\" try "
        "it out. Its code is in the current directory. Work out how a person "
        "starts it as it stands: read the README, the build files, the entry "
        "points and the tests. Do not create, change or delete any file, and "
        "do not start anything that keeps running.",
        "# Project requirements\n" + _requirements(requirements),
        "# What to answer\nThe one shell command that starts the project, "
        "run from the current directory, as the owner would type it. A "
        "program or a script: the command that runs it. A server: the "
        "command that starts it. A web page: the command that opens it "
        "(`open index.html` on macOS). A library with nothing to start: the "
        "command that runs its demo, or its tests. If the project needs "
        "installing first, chain it (`npm install && npm start`).",
        "# Your answer\nSay in a sentence or two why, then end your final "
        "message with one line of its own, exactly:\n"
        f"{RUN_MARK} <the command>\n"
        "or, if there is nothing in the directory that could run yet:\n"
        f"{RUN_MARK} {RUN_NONE}",
    )


# ---------------------------------------------------------------------------
# Reading the answers
# ---------------------------------------------------------------------------

def parse_run(text: str) -> Tuple[str, Optional[str]]:
    """The ``DROPBUILD-RUN:`` line of ``text``, taken out of it.

    Returns (the text without any such line, the command on the last one).
    The command is None when there is no such line, and "" when the line
    says there is nothing to run.  Backticks around the command go.
    """
    kept: List[str] = []
    command: Optional[str] = None
    for line in text.split("\n"):
        match = _RUN.match(line)
        if match is None:
            kept.append(line)
            continue
        value = match.group(1).strip().strip("*").strip()
        if len(value) >= 2 and value[0] == value[-1] == "`":
            value = value.strip("`").strip()
        if not value or _NOTHING.match(value):
            value = ""
        command = value
    return "\n".join(kept), command

def parse_result(text: str) -> Tuple[Optional[str], str, str]:
    """The verdict on the last ``DROPBUILD-RESULT:`` line of ``text``.

    Returns (verdict, detail, summary): the verdict upper-cased, or None
    when there is no such line; what follows it on that line and any lines
    after; and everything before it, as the agent's summary.
    """
    lines = text.rstrip().split("\n")
    for index in range(len(lines) - 1, -1, -1):
        match = _RESULT.match(lines[index])
        if match:
            verdict = match.group(1).upper()
            detail = " ".join([match.group(2).strip().strip("*`")]
                              + [line.strip() for line in lines[index + 1:]
                                 if line.strip()]).strip()
            summary = "\n".join(lines[:index]).strip()
            return verdict, detail, summary
    return None, "", text.strip()


def extract_json(text: str, wanted: Tuple[str, ...] = ()) -> Optional[dict]:
    """The last JSON object in ``text`` -- with one of ``wanted`` among its
    keys, when any are given.

    Tolerant of a fence around it and prose beside it, since the answer
    comes from a model: every ``{`` is tried as the start of an object, an
    object found is skipped past whole, and the last one standing wins.
    """
    decoder = json.JSONDecoder()
    found: Optional[dict] = None
    index = text.find("{")
    while index >= 0:
        try:
            obj, end = decoder.raw_decode(text, index)
        except ValueError:
            index = text.find("{", index + 1)
            continue
        if isinstance(obj, dict) and (not wanted or any(k in obj
                                                        for k in wanted)):
            found = obj
        index = text.find("{", end)
    return found


def parse_design(text: str) -> Tuple[Dict[str, Any], str]:
    """The design fields and any blocking question from a design answer."""
    obj = extract_json(text, tuple(model.DESIGN_KEYS))
    if obj is None:
        return {}, ""
    question = str(obj.get("blocking_question") or "").strip()
    return model.normalise_design(obj), question


def parse_plan(text: str) -> List[Dict[str, str]]:
    """The proposed tickets from a planning answer, cleaned up."""
    obj = extract_json(text, ("tickets",))
    if obj is None:
        return []
    out = []
    for item in obj.get("tickets") or []:
        if not isinstance(item, dict):
            continue
        title = str(item.get("title") or "").strip()
        if not title:
            continue
        priority = str(item.get("priority") or "normal").strip().lower()
        out.append({
            "title": title[:200],
            "description": str(item.get("description") or "").strip(),
            "priority": priority if priority in model.PRIORITIES
            else "normal",
        })
    return out
