# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Martin J. Gallagher
"""The manual: its frame, its check, its motifs and its build."""

from __future__ import annotations

import json
import os

from yardarm import manual


#: The program good_files() describes, beside its manual (DB-025).
TODO_PROGRAM = """\
import argparse
import sys

parser = argparse.ArgumentParser(prog="todo")
commands = parser.add_subparsers(dest="command")
add = commands.add_parser("add", help="add a todo")
add.add_argument("text")
add.add_argument("--due", metavar="DATE")
add.add_argument("--list", metavar="NAME")
add.add_argument("-q", "--quiet", action="store_true")
commands.add_parser("list", help="list the todos")
args = parser.parse_args()
if args.command == "add":
    print("added 1")
elif args.command == "list":
    print("1  milk")
    print("2  bread")
else:
    parser.print_help()
    sys.exit(2)
"""


def todo_run_command() -> str:
    import shlex
    import sys
    return f"{shlex.quote(sys.executable)} todo.py"


def good_files(name: str = "Todo") -> dict:
    """A small manual that passes the check, as {path: text} under manual/."""
    book = {
        "title": name, "subtitle": "A Guide and Reference",
        "author": "Martin J. Gallagher", "edition": "First edition",
        "year": 2026, "licence": "CC-BY-SA-4.0",
        "software": {"name": "todo", "version": "1.2.0",
                     "licence": "GPL-3.0-or-later",
                     "repository": "https://example.org/todo"},
        "ai-note": "Drafted with the help of an AI model.",
        "imprint": "Imprint: Independently published",
        "motif": "motif.json",
        "front": ["chapters/00-preface.md"],
        "parts": [
            {"file": "parts/1-getting-started.md",
             "chapters": ["chapters/01-first-steps.md"]},
            {"file": "parts/3-reference.md",
             "chapters": ["chapters/02-commands.md",
                          "chapters/03-glossary.md"]},
        ],
    }
    return {
        "manual/book.json": json.dumps(book, indent=2),
        "manual/parts/1-getting-started.md": "# Getting Started {.part}\n",
        "manual/parts/3-reference.md": "# Reference {.part}\n",
        "manual/chapters/00-preface.md":
            "# Preface {#preface}\n\nWhy this book exists.\n",
        "manual/chapters/01-first-steps.md":
            "# First Steps {#first-steps}\n\n"
            "[]{.ix t=\"installing\"}Install it with `pip install todo`.\n\n"
            "## Adding a todo {#first-steps-adding}\n\n"
            "[]{.ix t=\"`todo add`; due date!setting\"}Run "
            "`todo add \"milk\" --due friday`. See "
            "[the commands](#commands).\n\n"
            "```sh\n$ todo add milk\nadded 1\n```\n",
        "manual/chapters/02-commands.md":
            "# Commands {#commands}\n\n"
            "| Command | What it does |\n|---|---|\n"
            "| `todo add` | adds a todo |\n\n"
            "- []{.ix t=\"`todo add`!options\"}`--due DATE`: the due date\n"
            "- `--list NAME`: the list\n",
        "manual/chapters/03-glossary.md":
            "# Glossary {#glossary}\n\n**due date**: when it is due.\n",
        "manual/motif.json": json.dumps(manual.MOTIFS[0].to_dict()),
        "todo.py": TODO_PROGRAM,
    }


def write_files(root: str, files: dict) -> None:
    for path, text in files.items():
        full = os.path.join(root, path)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "w", encoding="utf-8") as handle:
            handle.write(text)


def test_a_new_manual_has_its_frame_and_says_what_is_missing(tmp_path):
    directory = str(tmp_path / "manual")
    manual.create(directory, "Todo", "Martin", manual.MOTIFS[1])
    book = manual.load_book(directory)
    assert book["licence"] == "CC-BY-SA-4.0"
    assert [p["file"] for p in book["parts"]] == [
        "parts/1-getting-started.md", "parts/2-guide.md",
        "parts/3-reference.md"]
    assert manual.load_motif(directory).key == "rack-room"
    problems = manual.check(directory)
    assert any("no chapters" in p for p in problems)
    assert not any("motif" in p for p in problems)


def test_a_finished_manual_passes(tmp_path):
    write_files(str(tmp_path), good_files())
    assert manual.check(str(tmp_path / "manual")) == []


def test_the_check_finds_what_a_build_would_trip_on(tmp_path):
    files = good_files()
    files["manual/chapters/02-commands.md"] = (
        "# Commands\n\nTODO: list them. See [nowhere](#nowhere).\n")
    files["manual/chapters/09-stray.md"] = "# Stray {#stray}\n"
    write_files(str(tmp_path), files)
    problems = "\n".join(manual.check(str(tmp_path / "manual")))
    assert "02-commands.md: its heading needs an id" in problems
    assert "still holds 'TODO'" in problems
    assert "02-commands.md has no index marks" in problems
    assert "links to #nowhere" in problems
    assert "chapters/09-stray.md is not listed" in problems


def test_the_book_has_its_pages(tmp_path):
    write_files(str(tmp_path), good_files())
    out = str(tmp_path / "out" / "todo.html")
    path, problems = manual.build_html(str(tmp_path / "manual"), out)
    assert problems == []
    page = open(path, encoding="utf-8").read()
    # The title page, the copyright page and the contents.
    assert "Martin J. Gallagher" in page
    assert "Copyright © 2026 Martin J. Gallagher." in page
    assert "https://creativecommons.org/licenses/by-sa/4.0/" in page
    assert "describing todo 1.2.0" in page
    assert '<h1>Contents</h1>' in page
    assert '<a href="#first-steps">1 First Steps</a>' in page
    assert '1.1</span> Adding a todo' in page
    # The index: entries, subentries, code in terms, links back.
    index = page[page.index('id="index"'):]
    assert "<code>todo add</code>" in index
    assert "due date" in index and "setting" in index
    assert "installing" in index
    # The motif's colours.
    assert manual.MOTIFS[0].field in page


def test_motifs_suggested_by_an_agent_are_read_safely():
    answer = "Here you are:\n" + json.dumps({"motifs": [
        {"name": "Signal box", "description": "A railway signal box.",
         "field": "#223344", "accent": "red", "ink": "#111111",
         "paper": "#fafafa", "ornament": "◆",
         "body_font": "Georgia; } body { display: none"},
        {"name": "No description"},
    ]})
    motifs = manual.parse_motifs(answer)
    assert [m.name for m in motifs] == ["Signal box"]
    motif = motifs[0]
    assert motif.source == "suggested"
    assert motif.field == "#223344"
    assert motif.accent == manual.Motif("", "", "").accent   # not a colour
    assert "display" not in motif.body_font                  # not CSS


def test_the_cover_is_checked_and_put_on_the_title_page(tmp_path):
    from yardarm.cover_template import COVER_LATEX
    files = good_files()
    files["manual/cover.latex"] = COVER_LATEX
    files["manual/cover.svg"] = (
        '<?xml version="1.0"?><svg xmlns="http://www.w3.org/2000/svg" '
        'viewBox="0 0 30 40"><rect id="sea" width="30" height="40" '
        'fill="#12332e"/></svg>')
    write_files(str(tmp_path), files)
    directory = str(tmp_path / "manual")
    assert manual.check_cover(directory, required=True) == []
    path, _ = manual.build_html(directory, str(tmp_path / "out.html"))
    page = open(path, encoding="utf-8").read()
    assert '<div class="art"><svg' in page and 'id="sea"' in page
    assert "<?xml" not in page


def test_a_cover_that_reaches_outside_itself_is_refused(tmp_path):
    files = good_files()
    files["manual/cover.latex"] = (
        "\\documentclass{article}\\immediate\\write18{rm -rf /}"
        "@@cover-width@@ @@made-up@@")
    files["manual/cover.svg"] = (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 3 4">'
        '<script>alert(1)</script></svg>')
    write_files(str(tmp_path), files)
    directory = str(tmp_path / "manual")
    problems = "\n".join(manual.check(directory))
    assert "writes files or runs commands" in problems
    assert "@@made-up@@" in problems
    assert "leaves out @@cover-height@@" in problems
    assert "holds a <script>" in problems
    path, _ = manual.build_html(directory, str(tmp_path / "out.html"))
    assert "<script>" not in open(path, encoding="utf-8").read()


def test_an_outline_is_listed_in_the_book(tmp_path):
    """DB-026: yardarm lists a whole manual's outline in book.json."""
    directory = str(tmp_path / "manual")
    manual.create(directory, "Todo", "Martin", manual.MOTIFS[0])
    manual.apply_outline(directory, {"story": "", "parts": [
        {"title": "Using It", "file": "parts/1-using-it.md", "chapters": [
            {"file": "chapters/01-a.md"}, {"file": "chapters/02-b.md"}]}]})
    book = manual.load_book(directory)
    assert book["front"] == ["chapters/00-preface.md"]
    assert book["parts"] == [{"file": "parts/1-using-it.md", "chapters": [
        "chapters/01-a.md", "chapters/02-b.md"]}]
    with open(os.path.join(directory, "parts", "1-using-it.md")) as handle:
        assert handle.read() == "# Using It {.part}\n"
