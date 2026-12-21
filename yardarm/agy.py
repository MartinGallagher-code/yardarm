# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Martin J. Gallagher
"""An agent on Google's Antigravity CLI, ``agy``, signed in with your own
Google account: a personal one, or a school or work (Workspace) one where
it is allowed.

≡ > Antigravity (or ``yardarm --agy [MODEL]``) sets it up:

1. **agy is there and signed in.**  ``agy login --status`` must say so; a
   run that is not signed in would otherwise wait for a browser sign-in
   that never comes.  Sign in once with ``agy login`` in a terminal.
2. **The model**, chosen from ``agy models``, or agy's own choice.
3. **A reply**: a one-word task is run exactly as the agent's runs will
   be, so a refused sign-in or an unknown model stops the setup with
   nothing changed.
4. **The settings** get ``[agent:agy]``, and, if you choose, it becomes the
   agent every project uses.

yardarm keeps no key for it: agy keeps its own sign-in.

**How it is run.**  ``agy -p`` takes its task on the command line, not on
standard input, and has been seen to hang when nobody is at a terminal,
so each run uses agy's ``stream-json`` input and output instead: the task
goes on standard input as one JSON message (``agy-stream-json`` in
:mod:`yardarm.agent`), and the final ``result`` event carries the reply,
whether it succeeded and the tokens it used.  Not signed in, agy then ends
at once with that reason rather than waiting.

The standard library only.
"""

from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from typing import List

from . import config

#: The agent the setup writes.
PROFILE = "agy"
#: The program that runs it.
PROGRAM = "agy"
INSTALL = "curl -fsSL https://antigravity.google/cli/install.sh | bash"
DOCS_PAGE = "https://antigravity.google/docs/cli/headless"
#: Reading runs plan and change nothing; building runs are not asked.
READ_ARGS = "--mode plan"
WRITE_ARGS = "--dangerously-skip-permissions"
#: How long the setup's one-word task may take.
CHECK_SECONDS = 180.0


class AgyError(Exception):
    """A step failed; the message says which and what to do."""


def _run(argv: List[str], timeout: float, stdin: str = "",
         cwd: str = "") -> subprocess.CompletedProcess:
    """``argv`` with ``stdin`` (or none: agy waits on an open standard
    input), its output caught; :class:`AgyError` when it cannot run."""
    try:
        return subprocess.run(
            argv, input=stdin.encode("utf-8"), capture_output=True,
            timeout=timeout, cwd=cwd or None,
            env=dict(os.environ, NO_COLOR="1"))
    except FileNotFoundError as exc:
        raise AgyError(_not_installed()) from exc
    except subprocess.TimeoutExpired as exc:
        raise AgyError(f"`{' '.join(argv[:3])}` did not finish in "
                       f"{int(timeout)} seconds.") from exc
    except OSError as exc:
        raise AgyError(f"Could not run {PROGRAM}: {exc}") from exc


def _not_installed() -> str:
    return (f"There is no `{PROGRAM}` on the PATH. Install Google's "
            f"Antigravity CLI ({INSTALL}), sign in with `agy login`, and "
            f"try again.")


def _text(data: bytes) -> str:
    from .agent import strip_ansi
    return strip_ansi(data.decode("utf-8", "replace")).strip()


def installed() -> bool:
    return shutil.which(PROGRAM) is not None


def check_signed_in() -> None:
    """Raise :class:`AgyError` unless agy is installed and signed in."""
    if not installed():
        raise AgyError(_not_installed())
    done = _run([PROGRAM, "login", "--status"], timeout=60)
    if done.returncode != 0:
        said = _text(done.stderr) or _text(done.stdout)
        raise AgyError(f"agy is not signed in ({said or 'no reason given'})."
                       f" Run `agy login` in a terminal once, with the "
                       f"Google account to use, and try again.")


_SLUG = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/@-]*$")


def models() -> List[str]:
    """The models ``agy models`` lists, as it orders them; [] when it lists
    none that can be read (the setup then offers agy's own choice)."""
    done = _run([PROGRAM, "models"], timeout=60)
    out: List[str] = []
    for line in _text(done.stdout).splitlines():
        line = line.strip().lstrip("-*•>").strip()
        if not line or line.lower().startswith(("error", "fetching",
                                                "available", "model")):
            continue
        # "Gemini 3 Pro (gemini-3-pro)" or "`gemini-3-pro`": the slug is
        # the bracketed part; otherwise the line's first word.
        quoted = re.search(r"[(`]([A-Za-z0-9][A-Za-z0-9._:/@-]*)[)`]", line)
        word = quoted.group(1) if quoted \
            else line.split()[0].strip("`'\",")
        if _SLUG.match(word) and word not in out:
            out.append(word)
    return out


def command(model: str = "") -> str:
    """The agent's command: agy on ``model`` (agy's own choice when ""),
    reading its task as one stream-json message."""
    chosen = f"--model {shlex.quote(model)} " if model else ""
    return (f"{PROGRAM} {chosen}--input-format stream-json "
            f"--output-format stream-json {{mode_args}}")


def ask(model: str = "", timeout: float = CHECK_SECONDS) -> str:
    """A one-word task, run as the agent's reading runs will be; its reply,
    or :class:`AgyError` with agy's reason."""
    from .agent import AgyStream
    argv = shlex.split(command(model).replace("{mode_args}", READ_ARGS))
    message = json.dumps({"event": "user", "message": {
        "content": "Reply with the one word: ready"}}) + "\n"
    with tempfile.TemporaryDirectory(prefix="yardarm-agy-") as folder:
        done = _run(argv, timeout=timeout, stdin=message, cwd=folder)
    stream = AgyStream()
    for line in _text(done.stdout).splitlines():
        stream.lines(line)
    if stream.got_result and not stream.is_error:
        return stream.final.strip()
    why = (stream.final if stream.got_result else "") \
        or _text(done.stderr) or f"it exited with status {done.returncode}"
    raise AgyError(f"agy did not answer{f' on {model}' if model else ''}: "
                   f"{why[:300]}")


def profile_lines(model: str = "") -> List[str]:
    """The ``[agent:agy]`` section: agy on ``model``."""
    return [
        f"[agent:{PROFILE}]",
        "; Written by ≡ > Antigravity: Google's Antigravity CLI (agy) on",
        f"; {model or 'its own choice of model'}, signed in with your Google "
        "account",
        "; (agy login). Setting up again rewrites this.",
        f"command = {command(model)}",
        f"read_args = {READ_ARGS}",
        f"write_args = {WRITE_ARGS}",
        "output = agy-stream-json",
    ]


@dataclass
class Outcome:
    model: str
    reply: str
    default: bool


def setup(model: str = "", make_default: bool = True) -> Outcome:
    """Check agy is signed in and answers on ``model``, then write the
    agent; nothing is changed unless the reply came."""
    model = model.strip()
    check_signed_in()
    reply = ask(model)
    if not config.write_section(f"agent:{PROFILE}", profile_lines(model)):
        raise AgyError(f"Could not write {config.config_path()}.")
    if make_default and not config.save_value("agent", "use", PROFILE):
        raise AgyError(f"Could not write {config.config_path()}.")
    return Outcome(model=model, reply=reply, default=make_default)
