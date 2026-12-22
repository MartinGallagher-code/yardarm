# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Martin J. Gallagher
"""A manual sized and shaped to its program (DB-052)."""

from __future__ import annotations

import json
import os

import pytest

from yardarm import manual, manualsizes, model, prompts
from yardarm.manualsizes import BOOK, GUIDE, HANDBOOK, PAGE

PAGE_TEXT = ("# Using Simple {#using}\n\nIt prints the answer to two plus "
             "two.\n\n```sh\n$ simple\n4\n```\n")


def outline(chapters: int, size: str = "", form: str = "",
            parts: int = 1) -> dict:
    out: dict = {"story": "", "parts": [
        {"title": f"Part {p}", "file": f"parts/{p}-part.md", "chapters": []}
        for p in range(1, parts + 1)]}
    for n in range(1, chapters + 1):
        out["parts"][(n - 1) % parts]["chapters"].append(
            {"file": f"chapters/{n:02d}-c.md", "title": f"C{n}",
             "id": f"c{n}", "covers": "Things."})
    if size:
        out["size"] = size
    if form:
        out["form"] = form
    return out


# -- measuring and choosing -------------------------------------------------------
def test_measure_counts_the_program_only(tmp_path):
    for name, text in {
            "src/app.py": "a = 1\n\n\nb = 2\n", "web/page.html": "<p>\n",
            "tests/test_app.py": "x\n" * 50, "src/test_more.py": "x\n" * 50,
            "ui/a.test.ts": "x\n" * 50, "node_modules/m/i.js": "x\n" * 50,
            ".venv/lib/z.py": "x\n" * 50, "manual/build.py": "x\n" * 50,
            "README.md": "x\n" * 50}.items():
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    assert manualsizes.measure(str(tmp_path)) == 3
    assert manualsizes.measure(str(tmp_path / "missing")) == 0


@pytest.mark.parametrize("lines, size", [
    (34, PAGE), (150, PAGE), (151, GUIDE), (888, GUIDE), (5839, HANDBOOK),
    (14628, BOOK), (0, BOOK)])
def test_the_ceiling_follows_the_program(lines, size):
    assert manualsizes.ceiling(lines) is size


def test_the_planner_is_told_to_go_small_and_to_choose_a_form():
    ticket = model.Ticket(id="T-1", title="Manual", kind=model.KIND_DOCS)
    tiny = prompts.outline_prompt("Simple", "2+2", ticket, [], [], lines=34)
    assert "When in doubt between two, take the smaller" in tiny
    assert "about 34 lines of code" in tiny
    assert "nothing larger than a one-page manual is accepted" in tiny
    assert '{"size": "page", "form": "..."' in tiny
    assert "`handbook`" not in tiny
    assert "rules of play" in tiny and "how-to" in tiny
    large = prompts.outline_prompt("Big", "R", ticket, [], [], lines=20_000)
    assert '"size": "page|guide|handbook|book"' in large
    assert "accepted" not in large


def test_settle_holds_an_outline_to_its_size():
    # Fourteen chapters for a program of 34 lines: refused, whatever it says.
    assert "too large for a program of about 34 lines" in \
        manualsizes.settle(outline(14, "book"), 34)
    assert "has at most 1" in manualsizes.settle(outline(14, "page"), 34)
    assert "has at most 1" in manualsizes.settle(outline(2), 34)
    assert "is not one of" in manualsizes.settle(outline(1, "tome"), 34)
    # Smaller than it might be is always fine.
    small = outline(3, "guide", "  how-to:\n one job each ", parts=2)
    assert manualsizes.settle(small, 20_000) == ""
    assert small["form"] == "how-to: one job each"
    assert [p["title"] for p in small["parts"]] == [""]      # no parts
    assert len(small["parts"][0]["chapters"]) == 3
    whole = outline(3, parts=2)
    assert manualsizes.settle(whole, 0) == "" and whole["size"] == "book"
    assert len(whole["parts"]) == 2


def test_the_rules_the_writers_get():
    assert prompts.manual_rules() == prompts.MANUAL_RULES     # as ever
    page = prompts.manual_rules(PAGE, "quick start")
    assert "one-page manual" in page and "Its form: quick start" in page
    assert "about 300 words" in page and "No index marks" in page
    assert "Getting Started" not in page
    hand = prompts.manual_rules(HANDBOOK, "rules of play")
    assert "the form wins" in hand and prompts.MANUAL_RULES in hand


# -- the files ----------------------------------------------------------------------
def _start(tmp_path, plan, lines):
    directory = str(tmp_path / "manual")
    manual.create(directory, "Simple", "Martin", manual.MOTIFS[0])
    assert manualsizes.pending(manual.load_book(directory))
    assert manualsizes.settle(plan, lines) == ""
    manual.apply_outline(directory, plan, lines)
    return directory


def test_a_page_is_one_page(tmp_path):
    directory = _start(tmp_path, outline(1, "page", "quick start"), 34)
    book = manual.load_book(directory)
    assert (book["size"], book["form"]) == ("page", "quick start")
    assert book["front"] == [] and book["subtitle"] == ""
    assert book["parts"] == [{"chapters": ["chapters/01-c.md"]}]
    assert os.listdir(os.path.join(directory, "parts")) == []
    assert os.listdir(os.path.join(directory, "chapters")) == []
    chapter = os.path.join(directory, "chapters", "01-c.md")
    with open(chapter, "w") as handle:
        handle.write(PAGE_TEXT)
    assert manual.check(directory) == []          # no index marks asked for
    path, _ = manual.build_html(directory, str(tmp_path / "out.html"))
    page = open(path, encoding="utf-8").read()
    assert '<body class="page">' in page and 'class="masthead"' in page
    for absent in ('<section class="titlepage">', '<section class="toc">',
                   '<section class="index"', 'class="chapnum"',
                   '<section class="part-page"'):
        assert absent not in page
    assert "Copyright ©" in page
    # Too long, or a second chapter, is a problem.
    with open(chapter, "a") as handle:
        handle.write("word " * 900)
    assert any("one-page manual and runs to" in p
               for p in manual.check(directory))
    book["parts"][0]["chapters"].append("chapters/02-c.md")
    manual._write_json(os.path.join(directory, "book.json"), book)
    assert any("at most 1 chapter, and it has 2" in p
               for p in manual.check(directory))


def test_a_guide_has_contents_and_a_book_keeps_everything(tmp_path):
    directory = _start(tmp_path, outline(2, "guide"), 500)
    for n in (1, 2):
        with open(os.path.join(directory, "chapters", f"0{n}-c.md"),
                  "w") as handle:
            handle.write(f"# C{n} {{#c{n}}}\n\nWords.\n")
    assert manual.check(directory) == []
    path, _ = manual.build_html(directory, str(tmp_path / "out.html"))
    page = open(path, encoding="utf-8").read()
    assert '<section class="toc">' in page
    assert '<section class="titlepage">' not in page
    # The program grows, and the manual is planned again as a book.
    plan = outline(4, "book", parts=2)
    assert manualsizes.settle(plan, 20_000) == ""
    manual.apply_outline(directory, plan, 20_000)
    book = manual.load_book(directory)
    assert book["front"] == ["chapters/00-preface.md"]
    assert os.path.exists(os.path.join(directory, "chapters",
                                       "00-preface.md"))
    assert book["subtitle"] == "A Guide and Reference"


def test_shrinking_keeps_what_someone_wrote(tmp_path):
    directory = str(tmp_path / "manual")
    manual.create(directory, "Simple", "Martin", manual.MOTIFS[0])
    preface = os.path.join(directory, "chapters", "00-preface.md")
    with open(preface, "w") as handle:
        handle.write("# Preface {#preface}\n\nMine.\n")
    plan = outline(1, "page")
    manualsizes.settle(plan, 34)
    manual.apply_outline(directory, plan, 34)
    assert os.path.exists(preface)
    assert any("00-preface.md is not listed" in p
               for p in manual.check(directory))


def test_a_manual_from_before_sizes_is_a_book():
    assert manualsizes.of({}) is BOOK and not manualsizes.pending({})
    assert not manualsizes.outgrown({}, 99_999)
    page = {"size": "page", "planned-lines": 34}
    assert not manualsizes.outgrown(page, 150)
    assert manualsizes.outgrown(page, 151)
    # Kept small on purpose when it might have been larger: left alone.
    assert not manualsizes.outgrown({"size": "page", "planned-lines": 900},
                                    1400)


# -- in the engine ---------------------------------------------------------------------
def _project(ws, engine, lines):
    with ws.lock:
        project = ws.create_project("Simple", git=False)
    engine.program_lines = lambda directory: lines
    ticket = engine.start_manual(project, "Martin", manual.MOTIFS[0])
    return project, ticket


def _answer(plan):
    return {"final": json.dumps(plan)}


def test_a_tiny_program_gets_a_page_in_one_run(ws, engine, script):
    from test_engine import drive, started
    project, ticket = _project(ws, engine, 34)
    assert list(project.tickets) == [ticket.id]        # no cover to draw
    # Asked for a book first: refused, and planned again.
    script.add("outline", _answer(outline(14, "book", parts=3)),
               _answer(outline(1, "page", "quick start")))
    script.add("edit", {"final": "Written.\nYARDARM-RESULT: DONE",
                        "write": {"manual/chapters/01-c.md": PAGE_TEXT}})
    started(engine, project)
    drive(engine, lambda: ticket.attempts == 1)
    assert "too large for a program of about 34 lines" in \
        ticket.comments[-1]["text"]
    drive(engine, lambda: ticket.column == model.REVIEW, steps=60)
    calls = script.calls()
    assert [c["stage"] for c in calls] == ["outline", "outline", "edit",
                                           "test"]
    writing = calls[2]["prompt"]
    assert "a one-page manual" in writing and "Its form: quick start" in \
        writing
    assert "padding, repetition" in calls[3]["prompt"]
    assert list(project.tickets) == [ticket.id]
    assert any("as a one-page manual (quick start): 1 chapter, written in "
               "one run" in line.text for line in project.log_snapshot())
    # Another motif needs no cover either.
    engine.set_motif(project, manual.MOTIFS[1])
    assert list(project.tickets) == [ticket.id]


def test_a_book_gets_its_cover_once_it_is_planned(ws, engine, script):
    from test_engine import drive, started
    project, ticket = _project(ws, engine, 20_000)
    script.add("outline", _answer(outline(3, "book", parts=2)))
    started(engine, project)
    drive(engine, lambda: len(project.tickets) == 2)
    [cover] = [t for t in project.tickets.values() if t is not ticket]
    assert cover.title.startswith(manual.COVER_TITLE)
    assert cover.depends_on == [ticket.id]


def test_a_program_that_outgrows_its_manual_has_it_planned_again(ws, engine):
    project, ticket = _project(ws, engine, 34)
    plan = outline(1, "page")
    manualsizes.settle(plan, 34)
    manual.apply_outline(project.manual_dir, plan, 34)
    first = project.new_ticket("Print more")
    second = project.new_ticket("Add everything")
    with ws.lock:
        engine._follow_up(project, first)
    [follow] = [t for t in project.tickets.values()
                if t.checklist]
    assert not follow.whole_manual                 # still a page's worth
    engine.program_lines = lambda directory: 3_000
    with ws.lock:
        engine._follow_up(project, second)
    assert follow.whole_manual
    assert engine.stage_for(follow) == model.STAGE_OUTLINE


def test_the_ticket_screen_says_what_it_is_to_be(ws, engine, settings):
    from test_app import draw
    from support import StubScreen
    from yardarm.app import App
    from yardarm.views import TicketView
    project, ticket = _project(ws, engine, 34)
    ticket.outline = outline(1, "page", "quick start")
    manualsizes.settle(ticket.outline, 34)
    text = draw(App(StubScreen(), ws, engine, settings),
                TicketView(project, ticket.id), keys=[ord("G")])
    assert "A one-page manual: quick start" in text


def test_a_program_that_takes_no_arguments_can_have_a_manual(tmp_path):
    from yardarm import runcheck
    import sys
    directory = _start(tmp_path, outline(1, "page"), 34)
    book = manual.load_book(directory)
    book["software"]["command"] = "simple"
    manual._write_json(os.path.join(directory, "book.json"), book)
    (tmp_path / "simple.py").write_text(
        "import sys\nif sys.argv[1:]:\n"
        "    sys.exit('simple: takes no arguments')\nprint(4)\n")
    chapter = os.path.join(directory, "chapters", "01-c.md")
    text = "# Using {#using}\n\n```bash {.run}\nsimple\n```\n\n```\n4\n```\n"
    with open(chapter, "w") as handle:
        handle.write(text)
    command = f"{sys.executable} simple.py"
    assert runcheck.check_commands(directory, str(tmp_path), command) == []
    # What it prints is still held to, and so is a flag it does not have.
    with open(chapter, "w") as handle:
        handle.write(text.replace("4", "5"))
    assert runcheck.check_commands(directory, str(tmp_path), command)
    with open(chapter, "w") as handle:
        handle.write("# Using {#using}\n\n```bash\nsimple --loud\n```\n")
    [problem] = runcheck.check_commands(directory, str(tmp_path), command)
    assert "--help" in problem
