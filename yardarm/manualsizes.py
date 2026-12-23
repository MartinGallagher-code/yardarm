# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Martin J. Gallagher
"""How big a manual should be (DB-052).

A program that prints the answer to 2+2 wants a page, not a book.  There are
four sizes, smallest first:

``page``
    one page, one chapter: what it is, how to run it, what it prints.
``guide``
    a few short chapters, no parts.
``handbook``
    up to eight chapters in two or three parts, with an index.
``book``
    the whole thing: preface, Getting Started, Guide, Reference, glossary,
    index and a paperback cover.

Nobody is asked.  The run that plans the manual reads the program and picks
the smallest size that covers what a user needs (:func:`choosing`) and the
form that suits it -- a quick start, how-tos, a game's rules of play, a
reference (:func:`forms`) -- and
yardarm holds it to a ceiling set by how much code there is
(:func:`measure`, :func:`ceiling`), so that a tiny program cannot be given
a book.  The size is kept in the manual's ``book.json`` and sets the rules
the writers get, what the check asks for and how the page is built.  When
the program outgrows it (:func:`outgrown`), the next follow-up plans the
manual again.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from typing import Any, Dict, List, Optional


@dataclass(frozen=True)
class Size:
    key: str
    name: str
    #: The most lines of program code it is the ceiling for; 0: no limit.
    lines: int
    max_chapters: int
    #: Whether it has parts, an index, and a preface with a printed cover.
    parts: bool
    index: bool
    full: bool
    #: The words to aim for, and the most the check lets through; 0: no
    #: limit.
    aim: int
    most: int
    #: The subtitle and title-page line a new one starts with.
    subtitle: str
    #: When to choose it, for the planner.
    when: str
    #: What it holds, for the planner and the writers.
    shape: str


PAGE = Size(
    "page", "one-page manual", 150, 1, False, False, False, 300, 800, "",
    "a program with one job, and few or no options: a script, a small "
    "command, a one-screen toy",
    "One chapter, about a page. What the program is, in a sentence or two; "
    "how to install and run it; what it prints or shows, with real output; "
    "and its options or keys in one short table, if it has any. Nothing "
    "else: no preface, no parts, no glossary, no index, no worked story.")
GUIDE = Size(
    "guide", "short guide", 1500, 4, False, False, False, 1200, 4000,
    "A short guide",
    "a small program with a handful of commands, options or screens",
    "Two to four short chapters, without parts, in the form chosen; what "
    "there is to look up -- commands, options, keys, settings -- in one "
    "table or list. No preface, no glossary, no index.")
HANDBOOK = Size(
    "handbook", "handbook", 6000, 8, True, True, False, 0, 0, "A handbook",
    "a program with several features that each need explaining, and enough "
    "options or settings to look up",
    "Four to eight chapters in two or three parts, named to suit the form, "
    "with an index. No preface; a glossary only if the program has words of "
    "its own that a reader will not know.")
BOOK = Size(
    "book", "full book", 0, 40, True, True, True, 0, 0,
    "A Guide and Reference",
    "a large program with many features, commands and settings, which people "
    "will learn over days and look things up in for years",
    "Parts named to suit the form -- for a guide and reference, Getting "
    "Started, a Guide that carries one worked story through every feature, "
    "and a Reference of every command, option, setting, file and exit status "
    "-- with a preface, a glossary and an index.")

#: Every size, smallest first.
SIZES = (PAGE, GUIDE, HANDBOOK, BOOK)
BY_KEY = {size.key: size for size in SIZES}

#: Files counted as program code.
CODE = frozenset(
    ".py .pyw .js .mjs .cjs .jsx .ts .tsx .vue .svelte .html .css .scss .sh "
    ".bash .zsh .go .rs .c .h .cc .cpp .cxx .hpp .m .mm .java .kt .kts "
    ".scala .rb .php .pl .pm .lua .swift .cs .fs .vb .r .jl .hs .ml .ex "
    ".exs .erl .clj .dart .zig .nim .sql .ps1".split())
#: Folders that are not the program: set up, built, or about it.
SKIP = frozenset(
    "node_modules __pycache__ venv env dist build target vendor coverage "
    "tests test spec specs __tests__ docs doc manual examples".split())
_TEST = re.compile(r"^(test_.*|conftest\.py|.*[._](test|spec)\.\w+)$")


def measure(directory: str, stop: int = 0) -> int:
    """The lines of program code under ``directory``, blank ones and tests
    left out; it may stop counting past ``stop``."""
    total = 0
    for top, dirs, files in os.walk(directory):
        dirs[:] = [d for d in dirs if d.lower() not in SKIP
                   and not d.startswith(".")]
        for name in files:
            if os.path.splitext(name)[1].lower() not in CODE \
                    or _TEST.match(name):
                continue
            try:
                with open(os.path.join(top, name), "rb") as handle:
                    total += sum(1 for line in handle if line.strip())
            except OSError:
                continue
            if stop and total > stop:
                return total
    return total


def ceiling(lines: int) -> Size:
    """The largest manual a program of ``lines`` lines may have; no limit
    when no code was found to go by."""
    if lines <= 0:
        return BOOK
    return next((s for s in SIZES if s.lines and lines <= s.lines), BOOK)


def rank(size: Size) -> int:
    return SIZES.index(size)


def of(book: Dict[str, Any]) -> Size:
    """The size of the manual with this ``book.json``.  One from before
    there were sizes, or not planned yet, is a book."""
    return BY_KEY.get(str(book.get("size") or ""), BOOK)


def pending(book: Dict[str, Any]) -> bool:
    """Whether the manual is new and its size is still to be chosen."""
    return "size" in book and not book["size"]


def outgrown(book: Dict[str, Any], lines: int) -> bool:
    """Whether the program, now ``lines`` long, may want a larger manual
    than it could have when this one was planned."""
    planned = book.get("planned-lines")
    if not isinstance(planned, int) or planned <= 0 or of(book) is BOOK:
        return False
    return rank(ceiling(lines)) > rank(ceiling(planned))


#: Forms a manual may take, as examples: the planner may name another.
FORMS = (
    ("quick start", "get it running and see it work; for a program with "
                    "one thing to do"),
    ("walkthrough", "one real use from start to finish; for a program used "
                    "in a set order, or learned by doing"),
    ("how-to", "a short recipe for each thing a user wants done; for a tool "
               "with many separate jobs"),
    ("reference", "everything listed to look up; for a library, an API, or "
                  "a command people already understand"),
    ("rules of play", "the aim, the controls, the rules and some tips; for "
                      "a game"),
    ("guide and reference", "a worked story to learn from, then everything "
                            "listed; for a large program that needs both"),
)
#: The longest form the planner may give, in characters.
FORM_LIMIT = 120


def form_of(book: Dict[str, Any]) -> str:
    """The form the planner gave the manual, or ""."""
    return str(book.get("form") or "")


def forms() -> str:
    """What the planner is told about choosing a form."""
    return ("The form is how the manual talks to its reader. Choose the one "
            "that suits this program and the people who use it; name parts "
            "and chapters to suit it, rather than taking Getting Started, "
            "Guide and Reference as given. Some forms:\n"
            + "\n".join(f"- {name}: {why}" for name, why in FORMS)
            + "\nOr another, in a few words of your own.")


def choosing(lines: int) -> str:
    """What the planner is told about choosing a size."""
    top = ceiling(lines)
    allowed = SIZES[:rank(top) + 1]
    out = [f"The program has about {lines} lines of code. " if lines > 0
           else "",
           "Choose the smallest size that tells a user everything they need, "
           "going by what the program does for its user -- the commands, "
           "options, settings, screens and files they meet -- not by how it "
           "is built inside. When in doubt between two, take the smaller. "
           "Installing, a first run and the reference can share a page. "
           "Never add a chapter to fill a shape out."]
    if top is not BOOK:
        out.append(f" For a program this small, nothing larger than a "
                   f"{top.name} is accepted.")
    text = "".join(out)
    for size in allowed:
        limit = f"at most {size.max_chapters} chapters" \
            if size.max_chapters > 1 else "exactly 1 chapter"
        words = f", about {size.aim} words in all" if size.aim else ""
        text += (f"\n\n`{size.key}` -- a {size.name} ({limit}{words}). For "
                 f"{size.when}. {size.shape}")
    return text


def settle(outline: Dict[str, Any], lines: int) -> str:
    """Give ``outline`` its size and shape: what is wrong with it, or "".

    With no size said, it is as large as the program may have.  A size
    without parts has its chapters in one unnamed part.
    """
    top = ceiling(lines)
    said = str(outline.get("size") or "").strip().lower()
    size: Optional[Size] = BY_KEY.get(said) if said else top
    if size is None:
        return (f"the outline's size {said!r} is not one of "
                f"{', '.join(BY_KEY)}")
    if rank(size) > rank(top):
        return (f"the outline plans a {size.name}, too large for a program "
                f"of about {lines} lines: at most a {top.name}")
    chapters: List[Dict[str, Any]] = [
        c for part in outline.get("parts") or []
        for c in part.get("chapters") or []]
    if len(chapters) > size.max_chapters:
        return (f"the outline has {len(chapters)} chapters; a {size.name} "
                f"has at most {size.max_chapters}")
    outline["size"] = size.key
    outline["form"] = " ".join(str(outline.get("form") or "").split()
                               )[:FORM_LIMIT]
    if not size.parts:
        outline["parts"] = [{"title": "", "file": "", "chapters": chapters}]
    return ""


def small(size: Size) -> bool:
    """Whether one writer writes it whole, in one run."""
    return not size.parts
