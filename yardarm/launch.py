# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Martin J. Gallagher
"""How a person starts a project's result, with nothing to configure.

Three places say how, and the first that has an answer wins:

1. **The owner**, who may type a command of their own (Project > Run
   command).  It is rarely needed.
2. **The agent.**  Every build and test run is asked to end with a
   ``YARDARM-RUN: <command>`` line saying how the project is started as it
   now stands, and the latest one is kept in ``project.json`` -- and with
   its ticket, since only that ticket's files are sure to support it until
   it is merged (:func:`resolve_ticket`).  When none has
   said, the owner can ask for a short read-only run that only answers that
   question (the *launch* stage).
3. **A guess from the files** in ``workspace/``: a Makefile with a ``run``
   target, a ``package.json`` with a ``start`` script, ``Cargo.toml``,
   ``go.mod``, a Python entry point, a ``run.sh``, an ``index.html``.

The command is a shell line, run by ``/bin/sh`` in ``workspace/`` -- or,
for a ticket not yet Done, in its own worktree, where its work is.
"""

from __future__ import annotations

import json
import os
import re
import sys
from typing import List, NamedTuple, Optional

#: Where a command came from.
FROM_OWNER = "you"
FROM_AGENT = "agent"
FROM_GUESS = "guess"

_MAKE_RUN = re.compile(r"^run\s*:(?!=)", re.MULTILINE)


class RunCommand(NamedTuple):
    """A command that starts the project, and where it came from."""

    command: str
    source: str          # FROM_OWNER, FROM_AGENT or FROM_GUESS
    why: str             # a few words for the screen


def opener() -> str:
    """The command that opens a file the way a double-click would."""
    return "open" if sys.platform == "darwin" else "xdg-open"


def _python(workspace: str) -> str:
    """The project's own interpreter if it has a virtual environment."""
    for venv in (".venv", "venv", "env"):
        if os.path.isfile(os.path.join(workspace, venv, "bin", "python")):
            return f"{venv}/bin/python"
    return "python3"


def _read(path: str, limit: int = 256 * 1024) -> str:
    try:
        with open(path, encoding="utf-8", errors="replace") as handle:
            return handle.read(limit)
    except OSError:
        return ""


def _package_scripts(workspace: str) -> dict:
    try:
        data = json.loads(_read(os.path.join(workspace, "package.json")))
    except ValueError:
        return {}
    scripts = data.get("scripts") if isinstance(data, dict) else None
    return scripts if isinstance(scripts, dict) else {}


def _python_packages(workspace: str) -> List[str]:
    """Packages with a ``__main__.py``, top level or under ``src/``."""
    found = []
    for base in ("", "src"):
        directory = os.path.join(workspace, base)
        try:
            names = sorted(os.listdir(directory))
        except OSError:
            continue
        for name in names:
            if name.startswith((".", "_")) or name in ("tests", "test"):
                continue
            if os.path.isfile(os.path.join(directory, name, "__main__.py")):
                found.append(os.path.join(base, name) if base else name)
    return found


def guess(workspace: str) -> Optional[RunCommand]:
    """A command that would start what is in ``workspace``, from its files
    alone; None when nothing there looks like something that runs."""
    def has(name: str) -> bool:
        return os.path.isfile(os.path.join(workspace, name))

    for name in ("Makefile", "makefile", "GNUmakefile"):
        if has(name) and _MAKE_RUN.search(_read(os.path.join(workspace,
                                                              name))):
            return RunCommand("make run", FROM_GUESS,
                              f"{name} has a run target")
    if has("package.json"):
        scripts = _package_scripts(workspace)
        for script, command in (("start", "npm start"),
                                ("dev", "npm run dev"),
                                ("serve", "npm run serve")):
            if script in scripts:
                return RunCommand(command, FROM_GUESS,
                                  f"package.json has a {script} script")
    if has("Cargo.toml"):
        return RunCommand("cargo run", FROM_GUESS, "a Rust project")
    if has("go.mod"):
        return RunCommand("go run .", FROM_GUESS, "a Go module")
    python = _python(workspace)
    if has("manage.py"):
        return RunCommand(f"{python} manage.py runserver", FROM_GUESS,
                          "a Django project")
    if has("__main__.py"):
        return RunCommand(f"{python} .", FROM_GUESS, "__main__.py")
    packages = _python_packages(workspace)
    if len(packages) == 1:
        package = packages[0]
        if package.startswith("src" + os.sep):
            return RunCommand(f"PYTHONPATH=src {python} -m "
                              f"{os.path.basename(package)}", FROM_GUESS,
                              f"{package}/__main__.py")
        return RunCommand(f"{python} -m {package}", FROM_GUESS,
                          f"{package}/__main__.py")
    for name in ("main.py", "app.py", "run.py", "server.py"):
        if has(name):
            return RunCommand(f"{python} {name}", FROM_GUESS, name)
    for name in ("run.sh", "start.sh"):
        if has(name):
            return RunCommand(f"sh {name}", FROM_GUESS, name)
    for name in ("index.html", os.path.join("public", "index.html"),
                 os.path.join("dist", "index.html")):
        if has(name):
            return RunCommand(f"{opener()} {name}", FROM_GUESS,
                              "a web page")
    return None


def resolve(project, directory: str = "") -> Optional[RunCommand]:
    """How to start ``project`` (a :class:`yardarm.store.Project`): the
    owner's command, else the agent's, else a guess from the files in
    ``directory`` -- where it is to run: the workspace, or a ticket's
    worktree -- or the workspace's."""
    if project.run_override:
        return RunCommand(project.run_override, FROM_OWNER, "your command")
    if project.run_command:
        said = project.run_from or "the agent"
        return RunCommand(project.run_command, FROM_AGENT,
                          f"the agent said so ({said})")
    return guess(directory or project.workspace_dir)


def resolve_merged(project, directory: str) -> Optional[RunCommand]:
    """How to start the merged work, in the workspace: by the command it
    was merged with, when a ticket still being built has since given
    another (DB-061)."""
    merged = project.merged_run
    if merged and project.run_command not in ("", merged) \
            and not project.run_override:
        return RunCommand(merged, FROM_AGENT,
                          "the agent said so, of the work merged so far")
    return resolve(project, directory)


def resolve_ticket(project, ticket, directory: str) -> Optional[RunCommand]:
    """How to start ``project`` as ``ticket`` has it in ``directory``.

    In a worktree of its own a ticket has its own work and what was merged
    before it was last brought up to date, and nothing of any other ticket
    still being built.  So a command that only such a ticket gave is not
    used there (DB-061): the owner's is, else the one this ticket's agent
    gave, else the merged work's, else a guess from the files.
    """
    if project.run_override or directory in ("", project.workspace_dir):
        return resolve(project, directory)
    own = ticket.run_command
    if not own and project.run_from == ticket.id:     # before 0.24.1
        own = project.run_command
    if own:
        return RunCommand(own, FROM_AGENT, f"the agent said so ({ticket.id})")
    merged = project.merged_run if ticket.run_base is None \
        else ticket.run_base
    if merged:
        return RunCommand(merged, FROM_AGENT,
                          "the agent said so, of the work merged so far")
    return guess(directory)
