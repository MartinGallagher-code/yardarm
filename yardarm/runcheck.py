# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Martin J. Gallagher
"""Whether the manual tells the truth about the program, tried on it.

:func:`yardarm.manual.check` checks the book's frame; this checks what it
says the program does, mechanically, as doctest does for code:

- every shell command in a chapter's ``bash``, ``sh`` or ``console`` block
  that runs the program -- by the command name in ``book.json``
  (``software.command``, else the software's name), or by the project's
  run command -- may use only flags that the program's ``--help`` lists
  (and, for a subcommand, ``PROGRAM SUBCOMMAND --help``);
- a block marked ``{.run}`` is run, and what it prints must be what the
  block after it shows.

Everything runs in the program's directory (a ticket's worktree), with a
timeout.  When the manual calls the program by a name that is not
installed, a small script of that name runs the project's run command in
its place.  A program that cannot be run at all is one problem, never a
pass.
"""

from __future__ import annotations

import os
import re
import shlex
import shutil
import signal
import subprocess
import tempfile
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Tuple

from . import manual

#: The class that marks a block to be run and its output compared.
RUN_CLASS = "run"
#: Languages whose blocks are shell commands.
SHELL_LANGS = ("bash", "sh", "shell", "console", "zsh", "shell-session")
#: How long ``--help`` may take, and a block marked to be run.
HELP_SECONDS = 20.0
RUN_SECONDS = 30.0
#: The most times one check runs the program.
MAX_RUNS = 50
#: The most output kept from one run.
OUTPUT_LIMIT = 256 * 1024
#: A run command that only opens a file in its application (a web page)
#: has no ``--help`` to ask: it is not used.
OPENERS = ("open", "xdg-open", "start", "explorer")

_OPERATORS = re.compile(r"^[|&;<>()]+$")
_ASSIGNMENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
_NUMBER = re.compile(r"^-\d")


class CannotRun(Exception):
    """The program could not be run to check the manual against it."""


@dataclass
class Block:
    """A fenced code block: where its body starts (line numbers count from
    1), its language and classes, and its lines."""

    path: str
    line: int
    lang: str
    classes: List[str]
    body: List[str] = field(default_factory=list)

    @property
    def shell(self) -> bool:
        return self.lang.lower() in SHELL_LANGS

    @property
    def run(self) -> bool:
        return RUN_CLASS in self.classes


@dataclass
class Command:
    """One command the manual shows that runs the program."""

    path: str
    line: int
    text: str
    prefix: Tuple[str, ...]          # the words that name the program
    args: List[str]                  # the words after them


def blocks(text: str, path: str) -> List[Block]:
    """Every fenced code block in a chapter, in order."""
    out: List[Block] = []
    current: Optional[Block] = None
    for number, line in enumerate(text.splitlines(), 1):
        if line.strip().startswith("```"):
            if current is None:
                lang, classes = manual.fence_info(line)
                current = Block(path, number + 1, lang, classes)
            else:
                out.append(current)
                current = None
            continue
        if current is not None:
            current.body.append(line)
    return out


def shell_lines(block: Block) -> List[Tuple[int, str]]:
    """The commands in a shell block, with their line numbers: in a console
    block (or any with ``$`` prompts) only the prompted lines; otherwise
    every line but blanks and comments.  A line ending in a backslash goes
    on with the next."""
    prompted = block.lang.lower() in ("console", "shell-session") or any(
        line.startswith("$ ") for line in block.body)
    out: List[Tuple[int, str]] = []
    pending = ""
    start = 0
    for offset, raw in enumerate(block.body):
        line = raw.rstrip()
        if not pending:
            if prompted:
                if not line.startswith("$ "):
                    continue
                line = line[2:]
            if not line.strip() or line.lstrip().startswith("#"):
                continue
            start = block.line + offset
        if line.endswith("\\"):
            pending += line[:-1] + " "
            continue
        out.append((start, (pending + line).strip()))
        pending = ""
    if pending:
        out.append((start, pending.strip()))
    return out


def _words(text: str) -> List[str]:
    """A shell line's words, quotes kept (so a quoted word is never taken
    for a flag), operators as words of their own."""
    lexer = shlex.shlex(text, posix=False, punctuation_chars=True)
    lexer.whitespace_split = True
    lexer.commenters = "#"
    try:
        return list(lexer)
    except ValueError:                 # an unclosed quote
        return text.split()


def _unquote(word: str) -> str:
    if len(word) >= 2 and word[0] == word[-1] and word[0] in "'\"":
        return word[1:-1]
    return word


def prefixes(book: Dict, run_command: str = "") -> List[Tuple[str, ...]]:
    """The words a command starts with when it runs the program: the
    command name (``software.command`` in book.json, else the software's
    name made into one word, with or without ``./``), and the run
    command's words, longest first."""
    software = book.get("software") if isinstance(book, dict) else None
    software = software if isinstance(software, dict) else {}
    names = []
    for value in (software.get("command"), software.get("name")):
        value = str(value or "").strip()
        if value:
            names.append(value if " " not in value else manual.slug(value))
            break
    out: List[Tuple[str, ...]] = []
    for name in names:
        out += [(name,), ("./" + name,)]
    words = [_unquote(w) for w in _words(run_command)
             if not _ASSIGNMENT.match(w)]
    if words and not any(_OPERATORS.match(w) for w in words):
        out.append(tuple(words))
    return sorted(dict.fromkeys(out), key=len, reverse=True)


def commands(block: Block, known: Sequence[Tuple[str, ...]]
             ) -> List[Command]:
    """The commands in a shell block that run the program."""
    out: List[Command] = []
    for number, text in shell_lines(block):
        segment: List[str] = []
        for word in _words(text) + [";"]:
            if not _OPERATORS.match(word):
                segment.append(word)
                continue
            while segment and (_ASSIGNMENT.match(segment[0])
                               or segment[0] in ("sudo", "env", "exec")):
                segment.pop(0)
            plain = tuple(_unquote(w) for w in segment)
            for prefix in known:
                if plain[:len(prefix)] == prefix:
                    out.append(Command(block.path, number, text, prefix,
                                       segment[len(prefix):]))
                    break
            segment = []
    return out


def flags(args: Sequence[str]) -> List[str]:
    """The flags in a command's words: ``--name`` (without any ``=value``)
    and ``-x``, up to a lone ``--``; not quoted words, numbers or ``-``."""
    out: List[str] = []
    for word in args:
        if word == "--":
            break
        if not word.startswith("-") or word == "-" or _NUMBER.match(word):
            continue
        out.append(word.split("=", 1)[0])
    return list(dict.fromkeys(out))


def listed(flag: str, help_text: str) -> bool:
    """Whether ``help_text`` lists ``flag``; ``-abc`` counts when it, or
    each of ``-a``, ``-b`` and ``-c``, is there."""
    def there(name: str) -> bool:
        return re.search(r"(?<![\w-])" + re.escape(name) + r"(?![\w-])",
                         help_text) is not None
    if there(flag):
        return True
    if not flag.startswith("--") and len(flag) > 2:
        return all(there("-" + letter) for letter in flag[1:])
    return False


def _normal(lines: Sequence[str]) -> List[str]:
    out = [line.rstrip() for line in lines]
    while out and not out[0]:
        out.pop(0)
    while out and not out[-1]:
        out.pop()
    return out


class Program:
    """Runs the program, and the manual's blocks, in its directory."""

    def __init__(self, directory: str, run_command: str = "",
                 names: Sequence[str] = ()) -> None:
        self.directory = os.path.abspath(directory)
        self.run_command = run_command.strip()
        self.runs = 0
        self.helps: Dict[str, str] = {}
        self.bin = tempfile.mkdtemp(prefix="yardarm-run-")
        first = [w for w in _words(self.run_command)
                 if not _ASSIGNMENT.match(w)][:1]
        for name in names:
            if not self.run_command or "/" in name or name in first:
                continue
            if shutil.which(name):
                continue               # installed: the reader's own
            path = os.path.join(self.bin, name)
            with open(path, "w", encoding="utf-8") as handle:
                handle.write(f"#!/bin/sh\ncd {shlex.quote(self.directory)} "
                             f"|| exit 127\nexec {self.run_command} \"$@\"\n")
            os.chmod(path, 0o755)

    def close(self) -> None:
        shutil.rmtree(self.bin, ignore_errors=True)

    def __enter__(self) -> "Program":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def run(self, script: str, timeout: float) -> Tuple[Optional[int], str]:
        """Run ``script`` with ``sh``: (exit status, or None when it took too
        long; what it printed, stdout and stderr together)."""
        if self.runs >= MAX_RUNS:
            raise CannotRun(f"the check stops after running the program "
                            f"{MAX_RUNS} times")
        self.runs += 1
        env = dict(os.environ)
        env["PATH"] = self.bin + os.pathsep + env.get("PATH", "")
        env.setdefault("TERM", "dumb")
        env["NO_COLOR"] = "1"
        try:
            process = subprocess.Popen(
                ["sh", "-c", script], cwd=self.directory, env=env,
                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT, start_new_session=True)
        except OSError as exc:
            raise CannotRun(f"sh could not start: {exc}") from exc
        try:
            out, _ = process.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except OSError:
                pass
            process.communicate()
            return None, ""
        text = out[:OUTPUT_LIMIT].decode("utf-8", "replace")
        return process.returncode, text

    def help(self, command: Command) -> str:
        """What ``--help`` says for a command's program, and for its
        subcommand when the first word after the program is one."""
        program = " ".join(command.prefix)
        top = self._help(program)
        first = next((_unquote(w) for w in command.args
                      if not w.startswith("-")), "")
        if first and re.fullmatch(r"[\w][\w.-]*", first) and \
                re.search(r"(?<![\w-])" + re.escape(first) + r"(?![\w-])",
                          top):
            try:
                return top + "\n" + self._help(f"{program} {first}")
            except CannotRun:
                return top
        return top

    def _help(self, program: str) -> str:
        if program in self.helps:
            return self.helps[program]
        invocation = f"{program} --help"
        code, text = self.run(invocation, HELP_SECONDS)
        if code is None:
            raise CannotRun(f"`{invocation}` did not finish in "
                            f"{HELP_SECONDS:.0f} seconds")
        # Help, from a program that ran: what it prints with a clean exit,
        # or a usage message (some print it and exit 1 or 2).
        helpful = code == 0 or re.search(r"(?i)\busage\b|\boptions\b",
                                         text) is not None
        if code in (126, 127) or not text.strip() or not helpful:
            said = text.strip().splitlines()[-1] if text.strip() else \
                "it printed nothing"
            raise CannotRun(f"`{invocation}` did not run (exit {code}: "
                            f"{said})")
        self.helps[program] = text
        return text


def check_commands(directory: str, program_dir: str = "",
                   run_command: str = "") -> List[str]:
    """What the manual in ``directory`` says of the program that is not
    so, tried on the program in ``program_dir`` (by default the folder
    that holds the manual); empty when it all holds, or when the manual
    shows nothing that runs the program."""
    book = manual.load_book(directory)
    if not book:
        return []
    first = [w for w in _words(run_command) if not _ASSIGNMENT.match(w)][:1]
    if first and first[0] in OPENERS:
        run_command = ""
    known = prefixes(book, run_command)
    found: List[Command] = []
    runs: List[Tuple[Block, Optional[Block]]] = []
    for kind, path in manual.reading_order(book):
        if kind == "part":
            continue
        try:
            with open(os.path.join(directory, path),
                      encoding="utf-8") as handle:
                text = handle.read()
        except OSError:
            continue
        chapter = blocks(text, path)
        for index, block in enumerate(chapter):
            if block.shell:
                found += commands(block, known)
            if block.run:
                after = chapter[index + 1] if index + 1 < len(chapter) \
                    else None
                runs.append((block, after))
    if not found and not runs:
        return []
    names = [p[0] for p in known if len(p) == 1 and "/" not in p[0]]
    problems: List[str] = []
    with Program(program_dir or os.path.dirname(os.path.abspath(directory)),
                 run_command, names) as program:
        try:
            for command in found:
                used = flags(command.args)
                if not used:
                    # Nothing to look up, so no --help to ask for: a
                    # program with no options may rightly refuse it.
                    continue
                text = program.help(command)
                program_name = " ".join(command.prefix)
                for flag in used:
                    if not listed(flag, text):
                        problems.append(
                            f"{command.path}:{command.line}: `{command.text}`"
                            f" uses {flag}, which `{program_name} --help` "
                            f"does not list")
            for block, after in runs:
                problems += _check_run(program, block, after)
        except CannotRun as exc:
            problems.append(f"the manual's commands could not be checked "
                            f"against the program: {exc}")
    return problems


def _check_run(program: Program, block: Block,
               after: Optional[Block]) -> List[str]:
    where = f"{block.path}:{block.line}"
    if after is None:
        return [f"{where}: a {{.{RUN_CLASS}}} block needs the block after it "
                f"to show what it prints"]
    script = "\n".join(text for _, text in shell_lines(block))
    code, text = program.run(script, RUN_SECONDS)
    if code is None:
        return [f"{where}: the {{.{RUN_CLASS}}} block did not finish in "
                f"{RUN_SECONDS:.0f} seconds"]
    if code == 127:
        said = text.strip().splitlines()[-1] if text.strip() else ""
        raise CannotRun(f"the {{.{RUN_CLASS}}} block at {where} did not run "
                        f"(exit 127: {said})")
    got, want = _normal(text.splitlines()), _normal(after.body)
    if got == want:
        return []
    for number, (mine, theirs) in enumerate(zip(got, want), 1):
        if mine != theirs:
            return [f"{where}: what the {{.{RUN_CLASS}}} block prints is not "
                    f"what the manual shows: line {number} is {mine!r}, the "
                    f"manual shows {theirs!r}"]
    shorter = "less" if len(got) < len(want) else "more"
    return [f"{where}: what the {{.{RUN_CLASS}}} block prints is not what "
            f"the manual shows: it prints {len(got)} lines, {shorter} than "
            f"the {len(want)} shown"]
