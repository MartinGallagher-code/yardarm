# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Martin J. Gallagher
"""The manual's commands, tried on the program (DB-025)."""

from __future__ import annotations

import json
import os

from yardarm import manual, runcheck

from test_manual import good_files, todo_run_command, write_files


def manual_with(tmp_path, chapter: str, **software) -> str:
    """A good manual whose commands chapter is ``chapter``; its folder."""
    files = good_files()
    files["manual/chapters/02-commands.md"] = (
        "# Commands {#commands}\n\n[]{.ix t=\"commands\"}The commands.\n\n"
        + chapter)
    if software:
        book = json.loads(files["manual/book.json"])
        book["software"].update(software)
        files["manual/book.json"] = json.dumps(book)
    write_files(str(tmp_path), files)
    return str(tmp_path / "manual")


def problems(tmp_path, chapter: str, run: str = "", **software):
    folder = manual_with(tmp_path, chapter, **software)
    assert manual.check(folder) == []                   # the frame is fine
    return runcheck.check_commands(folder, str(tmp_path),
                                   run or todo_run_command())


def test_fences_are_read_with_their_language_and_classes():
    assert manual.fence_info("```bash {.run}") == ("bash", ["run"])
    assert manual.fence_info("``` {.bash .run}") == ("bash", ["run"])
    assert manual.fence_info("```console") == ("console", [])
    assert manual.fence_info("```") == ("", [])
    found = runcheck.blocks("x\n```sh {.run}\na\n```\n\n```\nb\n```\n", "c.md")
    assert [(b.line, b.lang, b.run, b.body) for b in found] == [
        (3, "sh", True, ["a"]), (7, "", False, ["b"])]


def test_the_commands_that_run_the_program_are_found():
    block = runcheck.Block("c.md", 10, "bash", [], [
        "# a comment", "todo add milk --due friday",
        "LANG=C todo list | grep milk && ./todo add x \\",
        "  --list home", "git status --short", "echo 'todo --nope'"])
    known = runcheck.prefixes({"software": {"name": "todo"}},
                              "python3 -m todo")
    assert ("python3", "-m", "todo") in known and ("todo",) in known
    found = runcheck.commands(block, known)
    assert [(c.line, c.prefix, runcheck.flags(c.args)) for c in found] == [
        (11, ("todo",), ["--due"]), (12, ("todo",), []),
        (12, ("./todo",), ["--list"])]
    console = runcheck.Block("c.md", 1, "console", [], [
        "$ todo add milk -q", "added 1", "$ python3 -m todo list -- -x"])
    found = runcheck.commands(console, known)
    assert [(c.prefix, runcheck.flags(c.args)) for c in found] == [
        (("todo",), ["-q"]), (("python3", "-m", "todo"), [])]
    # The software's name, made one word, when there is no command name.
    assert ("todo-app",) in runcheck.prefixes({"software": {
        "name": "Todo app"}})
    assert set(runcheck.prefixes({"software": {"name": "Todo app",
                                               "command": "td"}})) == \
        {("td",), ("./td",)}
    assert runcheck.flags(["--due=friday", "-5", "-", "'--quoted'", "-xv"]) \
        == ["--due", "-xv"]


def test_a_flag_the_program_has_passes_and_one_it_lacks_does_not(tmp_path):
    good = ("```bash\ntodo add milk --due friday --list home -q\n"
            "todo list\n```\n")
    assert problems(tmp_path, good) == []
    bad = "Colour it:\n\n```sh\ntodo add milk --colour red\n```\n"
    found = problems(tmp_path, bad)
    assert found == [
        "chapters/02-commands.md:8: `todo add milk --colour red` uses "
        "--colour, which `todo --help` does not list"]


def test_a_run_block_must_print_what_the_block_after_it_shows(tmp_path):
    good = ("```bash {.run}\ntodo list\n```\n\nIt prints:\n\n"
            "```\n1  milk\n2  bread\n\n```\n")
    assert problems(tmp_path, good) == []
    bad = "```console {.run}\n$ todo list\n```\n\n```\n1  milk\n2  eggs\n```\n"
    assert problems(tmp_path, bad) == [
        "chapters/02-commands.md:6: what the {.run} block prints is not what "
        "the manual shows: line 2 is '2  bread', the manual shows '2  eggs'"]
    short = "```bash {.run}\ntodo list\n```\n\n```\n1  milk\n```\n"
    assert "it prints 2 lines, more than the 1 shown" in \
        problems(tmp_path, short)[0]
    alone = "```bash {.run}\ntodo list\n```\n"
    assert "needs the block after it" in problems(tmp_path, alone)[0]


def test_a_program_that_cannot_run_is_one_problem(tmp_path):
    chapter = ("```bash\ntodo add milk --due friday\ntodo add x --nope\n```\n"
               "```bash {.run}\ntodo list\n```\n```\n1  milk\n```\n")
    folder = manual_with(tmp_path, chapter)
    os.remove(str(tmp_path / "todo.py"))
    found = runcheck.check_commands(folder, str(tmp_path), todo_run_command())
    assert len(found) == 1
    assert found[0].startswith("the manual's commands could not be checked "
                               "against the program: `todo --help` did not "
                               "run (exit 2")
    # No run command and nothing installed by that name: the same.
    found = runcheck.check_commands(folder, str(tmp_path), "")
    assert len(found) == 1 and "exit 127" in found[0]


def test_nothing_is_run_when_the_manual_shows_no_commands(tmp_path):
    # The program is called zzz here, so first-steps' `todo add` is not it.
    folder = manual_with(tmp_path, "```python\nimport zzz\n```\n",
                         command="zzz")
    assert runcheck.check_commands(folder, str(tmp_path), "no-such-thing") \
        == []
    # A web page's opener has no --help to ask.
    folder = manual_with(tmp_path, "```sh\nopen index.html --x\n```\n",
                         command="zzz")
    assert runcheck.check_commands(folder, str(tmp_path),
                                   "open index.html") == []


def test_the_command_line_reports_them(tmp_path, capsys):
    folder = manual_with(tmp_path, "```sh\ntodo add milk --colour red\n```\n")
    assert manual.main(["check", folder, "--run", todo_run_command()]) == 1
    assert "uses --colour" in capsys.readouterr().out
    # Without --run, the project's own command, two folders up.
    with open(str(tmp_path.parent / "project.json"), "w") as handle:
        json.dump({"run_override": todo_run_command()}, handle)
    assert manual.main(["check", folder]) == 1
    assert "uses --colour" in capsys.readouterr().out
